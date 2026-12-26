CREATE TABLE point_history_240101(path_id bigint NOT NULL,issued_date bigint NOT NULL,changed_value text,connection_status boolean);
INSERT INTO point_history_240101 VALUES(1,1704034800000,E'한글,\n"quoted"',true),(2,1704034800001,NULL,NULL);
CREATE TABLE point_sec_history_240101 AS SELECT * FROM point_history_240101;
CREATE TABLE trend_history_2401 AS SELECT * FROM point_history_240101;
CREATE TABLE energy_display_2401(sensor_id integer,issued_date timestamp,station_id integer,value real,co2 real,cost real);
INSERT INTO energy_display_2401 VALUES(1,'2024-01-01',2,3,4,5);
CREATE TABLE running_time_history_2401(path_id integer,issued_date bigint,save_type integer,checked_time integer,running_time integer,accu_time integer,running_count integer,eng_value real,eng_accu_value real,previous_weight_value real);
INSERT INTO running_time_history_2401 VALUES(1,1704034800000,1,1,2,3,4,5,6,7);
