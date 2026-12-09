"""
Deep functional tests for nats-server (hardened AND vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_nats_deep.py -v --image localhost/safecontainers/nats:2.14.3-hardened
    python3 -m pytest test_nats_deep.py -v --image localhost/safecontainers/nats:2.14.3-vanilla
"""

import time

from conftest import (
    NatsClient,
    monitor_get,
    run_nats,
    wait_healthy,
)
from test_helpers import cleanup_container, image_version


class TestMonitoring:
    def test_healthz_ok(self, nats_container):
        _, _, monitor_port = nats_container
        status, body = monitor_get(monitor_port, "/healthz")
        assert status == 200
        assert body.get("status") == "ok"

    def test_varz_reports_version(self, nats_container, nats_image):
        _, _, monitor_port = nats_container
        _, varz = monitor_get(monitor_port, "/varz")
        assert varz["version"] == image_version(nats_image)

    def test_varz_ports(self, nats_container):
        _, _, monitor_port = nats_container
        _, varz = monitor_get(monitor_port, "/varz")
        assert varz["port"] == 4222

    def test_connz_counts_connections(self, nats_container):
        _, client_port, monitor_port = nats_container
        c = NatsClient(client_port)
        try:
            _, connz = monitor_get(monitor_port, "/connz")
            assert connz["num_connections"] >= 1
        finally:
            c.close()


class TestPubSub:
    def test_info_handshake(self, nc):
        assert "server_id" in nc.info
        assert nc.info["port"] == 4222

    def test_publish_subscribe_roundtrip(self, nc):
        nc.sub("t.hello", "1")
        nc.pub("t.hello", b"world")
        subject, payload, _ = nc.next_msg()
        assert subject == "t.hello" and payload == b"world"

    def test_wildcard_subscription(self, nc):
        nc.sub("t.wild.*", "2")
        nc.pub("t.wild.one", b"a")
        subject, payload, _ = nc.next_msg()
        assert subject == "t.wild.one" and payload == b"a"

    def test_request_reply(self, nats_container):
        _, client_port, _ = nats_container
        responder = NatsClient(client_port)
        requester = NatsClient(client_port)
        try:
            responder.sub("svc.echo", "10")
            requester.sub("_INBOX.reply1", "11")
            requester.pub("svc.echo", b"ping-me", reply="_INBOX.reply1")
            subject, payload, reply = responder.next_msg()
            assert subject == "svc.echo" and payload == b"ping-me"
            responder.pub(reply, b"pong-you")
            subject, payload, _ = requester.next_msg()
            assert subject == "_INBOX.reply1" and payload == b"pong-you"
        finally:
            responder.close()
            requester.close()

    def test_large_payload_512kb(self, nc):
        blob = b"x" * (512 * 1024)  # default max_payload is 1MB
        nc.sub("t.big", "3")
        nc.pub("t.big", blob)
        _, payload, _ = nc.next_msg(timeout=10)
        assert payload == blob

    def test_oversize_payload_rejected(self, nats_container):
        _, client_port, _ = nats_container
        c = NatsClient(client_port)
        try:
            blob = b"x" * (2 * 1024 * 1024)  # over default 1MB max_payload
            saw_err = False
            try:
                c._send(f"PUB t.toobig {len(blob)}", blob)
                c._send("PING")
            except ConnectionError:
                saw_err = True  # the server closed the connection mid-send: rejected
            deadline = time.monotonic() + 5
            while not saw_err and time.monotonic() < deadline:
                try:
                    line = c._read_line()
                except ConnectionError:
                    saw_err = True  # the server closed the connection: rejected
                    break
                if line.startswith(b"-ERR"):
                    assert b"Maximum Payload Violation" in line, line
                    saw_err = True
                    break
                if line == b"PONG":
                    break
            assert saw_err, "server accepted a payload over max_payload"
        finally:
            c.close()


class TestConfigAndFeatures:
    def test_custom_config_max_payload(self, docker_client, nats_image, tmp_path):
        conf = tmp_path / "custom.conf"
        conf.write_text("port: 4222\nhttp: 8222\nmax_payload: 524288\n")
        conf.chmod(0o644)
        container, _, monitor_port = run_nats(
            docker_client, nats_image,
            command=["--config", "/etc/nats/custom.conf"],
            volumes={str(conf): {"bind": "/etc/nats/custom.conf", "mode": "ro"}},
        )
        try:
            assert wait_healthy(monitor_port)
            _, varz = monitor_get(monitor_port, "/varz")
            assert varz["max_payload"] == 524288
        finally:
            cleanup_container(container)

    def test_jetstream_enabled_via_flag(self, docker_client, nats_image):
        container, _, monitor_port = run_nats(
            docker_client, nats_image, command=["-js", "--http_port", "8222"]
        )
        try:
            assert wait_healthy(monitor_port)
            status, jsz = monitor_get(monitor_port, "/jsz")
            assert status == 200
            # /jsz answers without -js too, with "disabled": true and max_memory 0.
            assert not jsz.get("disabled")
            assert jsz["config"]["max_memory"] > 0
        finally:
            cleanup_container(container)

    def test_server_name_flag(self, docker_client, nats_image):
        container, _, monitor_port = run_nats(
            docker_client, nats_image, command=["--name", "sc-test-server", "--http_port", "8222"]
        )
        try:
            assert wait_healthy(monitor_port)
            _, varz = monitor_get(monitor_port, "/varz")
            assert varz["server_name"] == "sc-test-server"
        finally:
            cleanup_container(container)


class TestLifecycle:
    def test_lame_duck_sigterm(self, docker_client, nats_image):
        container, _, monitor_port = run_nats(docker_client, nats_image)
        try:
            assert wait_healthy(monitor_port)
            container.stop(timeout=15)
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            # nats-server exits 0 on SIGTERM-initiated shutdown
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"
        finally:
            cleanup_container(container)

    def test_restart_keeps_serving(self, docker_client, nats_image):
        container, _, monitor_port = run_nats(docker_client, nats_image)
        try:
            assert wait_healthy(monitor_port)
            container.restart(timeout=10)
            container.reload()
            ports = container.attrs["NetworkSettings"]["Ports"]
            new_monitor = int(ports["8222/tcp"][0]["HostPort"])
            assert wait_healthy(new_monitor), "not healthy after restart"
        finally:
            cleanup_container(container)
