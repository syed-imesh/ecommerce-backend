-- Runs once, when the PostgreSQL volume is first initialised.
-- A separate database for the automated test-suite so tests never touch application data.
CREATE DATABASE ecommerce_test;
