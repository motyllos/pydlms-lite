-- SPDX-License-Identifier: MIT
-- Tabela meter_data dla examples/lg_to_mysql.py / table used by examples/lg_to_mysql.py
-- Użycie / usage: mysql -u root -p < examples/meter_data.sql
-- (alternatywnie / or: python3 examples/lg_to_mysql.py --meter <numer> --init-db)

CREATE DATABASE IF NOT EXISTS meter_data;
USE meter_data;

CREATE TABLE IF NOT EXISTS meter_data (
  id         INT(11)       NOT NULL AUTO_INCREMENT,
  meter      VARCHAR(20)   NOT NULL,
  energy_in  DECIMAL(12,2) NULL,
  energy_out DECIMAL(12,2) NULL,
  reactive_5 DECIMAL(12,2) NULL,
  reactive_6 DECIMAL(12,2) NULL,
  reactive_7 DECIMAL(12,2) NULL,
  reactive_8 DECIMAL(12,2) NULL,
  timestamp  TIMESTAMP     NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_meter (meter),
  KEY idx_timestamp (timestamp)
);

-- Użytkownik dla skryptu (dopasuj hasło; skrypt czyta je ze zmiennej METER_DB_PASSWORD):
-- CREATE USER IF NOT EXISTS 'meter_reader'@'localhost' IDENTIFIED BY '...';
-- GRANT SELECT, INSERT ON meter_data.* TO 'meter_reader'@'localhost';
-- FLUSH PRIVILEGES;
