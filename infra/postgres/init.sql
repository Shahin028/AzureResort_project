-- PostgreSQL bootstrap for Hotel & Resort App
-- Enables UUID generation and prepares logical replication for Debezium CDC.

CREATE EXTENSION IF NOT EXISTS "pgcrypto";
