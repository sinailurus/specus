-- 样本数据全部为虚构，只使用 v1.0.0 当时就有的列
INSERT INTO settings(key, value) VALUES ('connector_protocol', 'http2');
INSERT INTO credentials(id, kind, enc_value, created_at, updated_at)
VALUES (1, 'api_token', 'ZmFrZQ==', '2026-01-01T00:00:00', '2026-01-01T00:00:00');
INSERT INTO routes(id, tunnel_id, hostname, service, no_tls_verify, created_at)
VALUES (1, 'tunnel-test', 'app.example.com', 'http://localhost:8080', 0, '2026-01-01T00:00:00');
INSERT INTO connector_state(tunnel_id, enabled, last_exit, updated_at)
VALUES ('tunnel-test', 0, '', '2026-01-01T00:00:00');
