.PHONY: qa qa-db qa-ui

qa:
	cargo fmt --check
	cargo clippy --locked --all-targets -- -D warnings
	cargo test --locked
	cargo build --locked

qa-db:
	./scripts/test-postgres.sh

qa-ui:
	cd tests-ui && npm ci && npm test && DBMT_WEBKIT=1 npm test

.PHONY: package-mac
package-mac:
	npm exec --yes --package @tauri-apps/cli@2.13.1 -- tauri build --bundles app -- --locked
	codesign --force --sign - --timestamp=none "target/release/bundle/macos/DB Migration Tool Rust.app"
	codesign --verify --strict "target/release/bundle/macos/DB Migration Tool Rust.app"

.PHONY: qa-protected package-protected
PYTHON ?= python3
qa-protected:
	$(PYTHON) -B -X utf8 -m unittest discover -s scripts -p test_build_protected.py

package-protected: qa-protected
	$(PYTHON) -B -X utf8 scripts/build_protected.py
