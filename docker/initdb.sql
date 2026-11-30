-- Runs once when the Postgres volume is created.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE DATABASE drone_test;
\connect drone_test
CREATE EXTENSION IF NOT EXISTS vector;
