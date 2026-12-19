import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromium, webkit } from "playwright";

const { app } = JSON.parse(readFileSync(new URL("../tauri.conf.json", import.meta.url)));
const source = { host: "src.test", port: 5432, database: "old", user: "reader", tls: true };
const target = { host: "dst.test", port: 5433, database: "new", user: "writer", tls: true };
const profile = { name: "일별 이관", mode: "copy", source, target };
const secret = { source: "sample-one", target: "sample-two", passphrase: "" };
const license = { status: "valid", restricted: false, expires: "2099-01-01", machine_id: "sample", message: "" };
const first = "point_history_260711";
const second = "point_history_260712";
const scope = { start: "2026-07-11", end: "2026-07-12", kinds: ["PH"] };
const plan = { id: "scan-1", partitions: [{ name: first, rows: 0 }, { name: second, rows: 7 }] };
const progress = { run_id: "new", phase: "run", partition: second, done: 0, total: 1, bytes: 0, rows: 0, elapsed: 1 };
let browser;
before(async () => {
  const engine = process.env.DBMT_WEBKIT === "1" ? webkit : chromium;
  browser = await engine.launch();
});
after(async () => { await browser.close(); });

async function openApp(t, overview, commands = {}) {
  const errors = [];
  const page = await browser.newPage({ viewport: { width: 760, height: 500 } });
  t.after(async () => {
    await page.close();
    assert.deepEqual(errors, []);
  });
  page.setDefaultTimeout(4000);
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin !== "https://dbmt.test" || !/^\/[\w./-]+$/.test(url.pathname)) {
      return route.abort();
    }
    await route.fulfill({
      path: fileURLToPath(new URL("../ui" + url.pathname, import.meta.url)),
      headers: { "Content-Security-Policy": app.security.csp },
    });
  });
  const ipc = {
    overview: () => ({ license, profiles: [], history: [], active: null, ...overview }),
    progress: () => overview.active ?? null,
    ...commands,
  };
  await page.exposeFunction("invoke", (name, args) => {
    if (!Object.hasOwn(ipc, name)) return errors.push("예상하지 않은 명령 " + name);
    return ipc[name](args);
  });
  await page.addInitScript(() => { window.__TAURI__ = { core: { invoke: window.invoke } }; });
  await page.goto("https://dbmt.test/index.html");
  return page;
}

async function fillEndpoint(page, side, endpoint) {
  const form = page.locator("#" + side);
  for (const field of ["host", "port", "database", "user"]) {
    await form.locator("input[name=" + field + "]").fill(String(endpoint[field]));
  }
  await form.locator("input[name=password]").fill(secret[side]);
}

async function assertInView(page, selector) {
  const { width, height } = page.viewportSize();
  const box = await page.locator(selector).boundingBox();
  assert.ok(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height,
    selector + " 버튼이 화면 밖에 있습니다.");
}

test("연결 테스트에는 비밀번호를 보내고 저장한 프로필에서는 제외한다", async t => {
  const state = { profiles: [] };
  let connection;
  let saved;
  const page = await openApp(t, state, {
    test_connection: args => {
      connection = args;
      return "PostgreSQL 9.3";
    },
    save_profile: args => {
      saved = args;
      state.profiles.push(args.profile);
    },
  });
  await page.fill("#profile-name", profile.name);
  await fillEndpoint(page, "source", source);
  await fillEndpoint(page, "target", target);
  await page.click("#source button.test");
  await page.click("#save");
  await page.locator("#profiles button.load").waitFor();
  assert.deepEqual(connection, { endpoint: source, password: secret.source });
  assert.deepEqual(saved, { profile: { ...profile, folder: "" } });
  await page.fill("#source input[name=host]", "another.test");
  assert.equal(await page.inputValue("#source input[name=password]"), "");
  await page.locator("#profiles button.load").click();
  assert.equal(await page.inputValue("#target input[name=password]"), "");
});

test("범위를 바꾸면 선택이 지워지고 마지막 탐색의 선택분만 실행한다", async t => {
  const state = { profiles: [profile] };
  const scans = [];
  let started;
  const page = await openApp(t, state, {
    scan: args => {
      scans.push(args);
      return { ...plan, id: "scan-" + scans.length };
    },
    start: args => {
      started = args;
      state.active = progress;
      return "new";
    },
    stop: () => {
      state.active = null;
      const stopped = {
        id: "new", status: "stopped", profile, scope, selected: [second], bytes: 2097152, elapsed: 4,
        completed: {}, message: "이번 파티션을 중지했습니다.", updated: "2026-07-13T00:00:00Z",
      };
      state.history = [{ ...stopped, id: "other", message: "다른 작업입니다." }, stopped];
    },
  });
  await page.click("#profiles button.load");
  await page.fill("#source input[name=password]", secret.source);
  await page.fill("#target input[name=password]", secret.target);
  await assertInView(page, "#next");
  await page.click("#next");
  assert.equal(await page.inputValue("#start-date"), await page.inputValue("#end-date"));
  await page.fill("#start-date", scope.start);
  await page.fill("#end-date", "2026-07-13");
  await page.click("#scan");
  const boxes = page.locator("#partitions input[type=checkbox]");
  await boxes.first().waitFor();
  await page.fill("#end-date", scope.end);
  assert.equal(await boxes.count(), 0);
  assert.ok(await page.isDisabled("#start"));
  await page.click("#scan");
  await boxes.first().waitFor();
  assert.deepEqual(scans[1], { profile: { ...profile, folder: "" }, secret, scope });
  await boxes.first().uncheck();
  await boxes.last().check();
  await assertInView(page, "#start");
  await page.click("#start");
  assert.equal(started, undefined);
  await page.click("#confirm");
  await page.locator("#partition").filter({ hasText: second }).waitFor();
  await assertInView(page, "#stop");
  assert.deepEqual(started, { id: "scan-2", selected: [second], secret });
  await page.click("#stop");
  await page.locator("#stop").waitFor({ state: "hidden" });
  await page.getByText("이번 파티션을 중지했습니다.", { exact: true }).waitFor();
  assert.equal(await page.textContent("#bytes"), "2.0 MiB");
  assert.equal(await page.textContent("#rate"), "512.0 KiB/s");
  assert.equal(await page.textContent("#elapsed"), "00:00:04");
});

test("제한 모드에서는 저장과 새 실행을 막고 기존 작업만 재개한다", async t => {
  const run = {
    id: "prior", status: "stopped", profile, scope, selected: [first, second], bytes: 0, elapsed: 2,
    completed: { [first]: 0 }, message: "중지됨", updated: "2026-07-13T00:00:00Z",
  };
  const state = {
    license: { ...license, status: "expired", restricted: true, message: "만료" },
    profiles: [profile], history: [run],
  };
  let resumed;
  const page = await openApp(t, state, {
    scan: () => plan,
    resume: args => {
      resumed = args;
      state.active = { ...progress, run_id: "prior", done: 1, total: 2 };
      return "prior";
    },
  });
  await page.click("#profiles button.load");
  assert.ok(await page.isDisabled("#save"));
  await page.click("#next");
  await page.click("#scan");
  await page.locator("#partitions input[type=checkbox]").first().waitFor();
  assert.ok(await page.isDisabled("#start"));
  await page.click("#history-tab");
  await page.click("#history-list button.details");
  await page.fill("#review input[name=source]", secret.source);
  await page.fill("#review input[name=target]", secret.target);
  await assertInView(page, "#confirm");
  await page.click("#confirm");
  await page.locator("#stop").waitFor();
  assert.deepEqual(resumed, { id: "prior", secret });
});

test("가져오기는 대상과 파일 암호만 전달하며 프로필 이름은 글자로 표시한다", async t => {
  const imported = {
    name: "<b>받은 자료</b>", mode: "import", target, folder: "/example",
  };
  let request;
  const page = await openApp(t, { profiles: [imported] }, {
    scan: args => {
      request = args;
      return plan;
    },
  });
  await page.getByText(imported.name, { exact: true }).click();
  await page.fill("#target input[name=password]", secret.target);
  await page.fill("#passphrase", "sample-file");
  await page.click("#next");
  await page.click("#scan");
  await page.locator("#partitions input[type=checkbox]").first().waitFor();
  assert.deepEqual(request.profile, { ...imported, source: null });
  assert.deepEqual(request.secret, { source: "", target: secret.target, passphrase: "sample-file" });
  assert.equal(await page.evaluate(() => document.body.scrollWidth > innerWidth), false);
});

test("내보내기 암호 불일치를 막고 이관 방식을 바꾸면 비밀값을 지운다", async t => {
  const page = await openApp(t, { profiles: [profile] }, { choose_folder: () => "/sample" });
  await page.click("#profiles button.load");
  await page.getByText("파일 내보내기", { exact: true }).click();
  await page.click("#browse");
  await page.waitForFunction(() => document.querySelector("#folder").value === "/sample");
  await page.fill("#source input[name=password]", secret.source);
  await page.fill("#passphrase", "sample-file");
  await page.fill("#repeat", "different");
  await page.click("#next");
  await page.locator("#notice.error").waitFor();
  assert.ok(await page.isVisible("#setup"));
  await page.getByText("DB 간 복사", { exact: true }).click();
  assert.equal(await page.inputValue("#source input[name=password]"), "");
  assert.equal(await page.inputValue("#passphrase"), "");
  assert.equal(await page.inputValue("#repeat"), "");
});

test("프로필 삭제를 취소하면 유지하고 확인할 때 한 번만 삭제한다", async t => {
  const state = { profiles: [profile] };
  const deletions = [];
  const page = await openApp(t, state, {
    delete_profile: args => {
      deletions.push(args);
      state.profiles = [];
    },
  });
  const remove = page.getByRole("button", { name: profile.name + " 프로필 삭제" });
  await remove.click();
  await page.click("#question .dismiss");
  await remove.click();
  assert.deepEqual(deletions, []);
  await page.click("#accept");
  await remove.waitFor({ state: "detached" });
  assert.deepEqual(deletions, [{ name: profile.name }]);
});

test("등록이 끝나면 제한 모드를 해제하고 입력한 키를 지운다", async t => {
  const state = { license: { ...license, status: "missing", restricted: true } };
  let submitted;
  const page = await openApp(t, state, {
    register: args => {
      submitted = args;
      state.license = license;
      return license;
    },
  });
  await page.click("#license-button");
  assert.ok(await page.isDisabled("#save"));
  await page.fill("#key", "  sample-license  ");
  await page.click("#register");
  await page.locator("#license-dialog").waitFor({ state: "hidden" });
  assert.deepEqual(submitted, { key: "sample-license" });
  assert.ok(await page.isEnabled("#save"));
  await page.click("#license-button");
  assert.equal(await page.inputValue("#key"), "");
});

test("첫 조회에 실패하면 재시도하여 저장한 프로필을 불러온다", async t => {
  let attempts = 0;
  const page = await openApp(t, {}, {
    overview: () => {
      if (++attempts === 1) throw new Error("이력 읽기 실패");
      return { license, profiles: [profile], history: [], active: null };
    },
  });
  await page.click("#retry");
  await page.click("#profiles button.load");
  assert.equal(await page.inputValue("#profile-name"), profile.name);
});

test("페이지와 검색 결과를 오가도 선택 항목과 합계가 유지된다", async t => {
  const partitions = Array.from({ length: 101 }, (_, index) => {
    const iso = new Date(Date.UTC(2026, 0, index + 1)).toISOString();
    return { name: "point_history_" + iso.slice(2, 10).replaceAll("-", ""), rows: 1 };
  });
  const page = await openApp(t, { profiles: [profile] }, {
    scan: () => ({ id: "large", partitions }),
  });
  await page.click("#profiles button.load");
  await page.click("#next");
  await page.fill("#start-date", "2026-01-01");
  await page.fill("#end-date", "2026-04-11");
  await page.click("#scan");
  await page.uncheck("#all");
  await page.click("#next-page");
  await page.getByLabel("point_history_260411").check();
  await page.fill("#filter", "2601");
  await page.check("#all");
  await page.fill("#filter", "");
  assert.match(await page.textContent("#selection"), /32\s*\/\s*101개 선택.*32 rows/);
  await page.click("#start");
  await page.click("#review summary");
  assert.equal(await page.locator("#review li").count(), 32);
  assert.equal(await page.locator("#review li").last().textContent(), "point_history_260411");
});

test("체크포인트가 모두 있어도 실패한 작업은 다시 검증하고 완료한 작업은 조회만 한다", async t => {
  const failed = {
    id: "failed", profile, scope, selected: [first], status: "failed", bytes: 0, elapsed: 2,
    completed: { [first]: 0 }, message: "검증 실패", updated: "2026-07-13T00:00:00Z",
  };
  const state = { history: [failed, { ...failed, id: "done", status: "completed", message: "완료" }] };
  let resumed;
  const page = await openApp(t, state, {
    resume: args => {
      resumed = args.id;
      state.active = { ...progress, run_id: resumed, partition: first };
      return resumed;
    },
  });
  await page.click("#history-tab");
  const details = page.locator("#history-list button.details");
  await details.last().click();
  assert.ok(await page.isHidden("#confirm"));
  await page.click("#review .dismiss");
  await details.first().click();
  await page.click("#confirm");
  await page.locator("#stop").waitFor();
  assert.equal(resumed, "failed");
});

test("상태 램프는 대기·확인 중·정상·오류를 고정된 색으로 구분한다", async t => {
  const lamps = { idle: "rgb(100, 116, 139)", busy: "rgb(245, 158, 11)", ok: "rgb(34, 197, 94)", error: "rgb(220, 38, 38)" };
  const runOf = status => ({
    id: status, status, profile, scope, selected: [first], completed: status === "completed" ? { [first]: 0 } : {},
    bytes: 0, elapsed: 1, message: "", updated: "2026-07-13T00:00:00Z",
  });
  const state = { profiles: [profile], history: ["completed", "stopped", "failed"].map(runOf) };
  let release;
  const page = await openApp(t, state, {
    test_connection: args => args.endpoint.database === "old"
      ? new Promise(resolve => { release = () => resolve("PostgreSQL 9.3"); })
      : Promise.reject("DB 인증에 실패했습니다."),
  });
  const lamp = selector => page.locator(selector).first()
    .evaluate(node => getComputedStyle(node, "::before").backgroundColor);
  await page.click("#profiles button.load");
  assert.equal(await lamp("#source .test-status"), lamps.idle);
  await page.uncheck("#target input[name=tls]");
  assert.equal(await lamp("#target .test-status"), lamps.busy);
  await page.check("#target input[name=tls]");
  await page.click("#source button.test");
  await page.waitForFunction(() => document.querySelector("#source .test-status").dataset.state === "busy");
  assert.equal(await lamp("#source .test-status"), lamps.busy);
  release();
  await page.waitForFunction(() => document.querySelector("#source .test-status").dataset.state === "ok");
  assert.equal(await lamp("#source .test-status"), lamps.ok);
  await page.click("#target button.test");
  await page.waitForFunction(() => document.querySelector("#target .test-status").dataset.state === "error");
  assert.equal(await lamp("#target .test-status"), lamps.error);
  await page.click("#history-tab");
  assert.equal(await lamp(".state.completed"), lamps.ok);
  assert.equal(await lamp(".state.stopped"), lamps.busy);
  assert.equal(await lamp(".state.failed"), lamps.error);
  const running = await openApp(t, { profiles: [profile], active: progress });
  await running.waitForFunction(() => document.querySelector("#phase").dataset.state === "ok");
  assert.equal(await running.locator("#phase").evaluate(node => getComputedStyle(node, "::before").backgroundColor), lamps.ok);
});
