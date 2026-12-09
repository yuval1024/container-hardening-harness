"""
Deep functional tests for mosquitto (hardened AND vanilla — vanilla is ground truth).

Run:
    python3 -m pytest test_mosquitto_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/mosquitto:2.1.2-hardened
    python3 -m pytest test_mosquitto_deep.py -v -o "addopts=" \
        --image localhost/safecontainers/mosquitto:2.1.2-vanilla

All brokers run with a mounted mosquitto.conf (listener 1883, allow_anonymous
true) except the auth tests, which use a password_file. MQTT traffic uses the
raw MQTT 3.1.1 client from conftest (no paho-mqtt dependency).
"""

import os
import tempfile
import threading
import time
import uuid

import pytest
from conftest import (
    ANON_CONF,
    MqttClient,
    run_mosquitto,
    wait_for_connack,
)
from test_helpers import cleanup_container, image_version


def _topic(prefix: str) -> str:
    """Unique topic per test run so module-scoped broker state never bleeds."""
    return f"{prefix}/{uuid.uuid4().hex[:8]}"


class TestBrokerBasics:
    def test_starts_with_mounted_config(self, broker):
        """Broker runs with the mounted anon config and opened port 1883."""
        container, _ = broker
        container.reload()
        assert container.status == "running"
        logs = container.logs().decode()
        assert "Opening ipv4 listen socket on port 1883" in logs
        assert "Config loaded from /mosquitto/config/mosquitto.conf" in logs

    def test_version_banner_in_logs(self, broker, mosquitto_image):
        container, _ = broker
        expected = image_version(mosquitto_image)
        assert expected
        assert f"mosquitto version {expected} starting" in container.logs().decode()

    def test_connect_returns_connack_accepted(self, broker):
        _, port = broker
        c = MqttClient(port)
        try:
            assert c.connack_rc == 0
        finally:
            c.disconnect()

    def test_broker_process_runs_nonroot(self, broker):
        """Broker process must not run as root: hardened runs uid 10001 via
        USER; official vanilla starts root and drops to its mosquitto user."""
        container, _ = broker
        exit_code, out = container.exec_run(["cat", "/proc/1/status"])
        assert exit_code == 0
        uid_line = [ln for ln in out.decode().splitlines() if ln.startswith("Uid:")][0]
        uids = uid_line.split()[1:]
        assert "0" not in uids, f"broker running as root: {uid_line}"


class TestPubSub:
    def test_roundtrip_qos0(self, broker, client):
        _, port = broker
        topic = _topic("t/qos0")
        sub = MqttClient(port)
        try:
            assert sub.subscribe(topic) == 0
            client.publish(topic, b"hello-qos0")
            msg = sub.recv_message()
            assert (msg.topic, msg.payload, msg.qos) == (topic, b"hello-qos0", 0)
        finally:
            sub.disconnect()

    def test_qos1_publish_receives_puback_and_delivers(self, broker, client):
        _, port = broker
        topic = _topic("t/qos1")
        sub = MqttClient(port)
        try:
            assert sub.subscribe(topic, qos=1) == 1
            # publish() asserts the PUBACK (mid-matched) internally
            client.publish(topic, b"hello-qos1", qos=1)
            msg = sub.recv_message()
            assert (msg.topic, msg.payload, msg.qos) == (topic, b"hello-qos1", 1)
        finally:
            sub.disconnect()

    def test_qos2_full_handshake(self, broker, client):
        _, port = broker
        topic = _topic("t/qos2")
        sub = MqttClient(port)
        try:
            assert sub.subscribe(topic, qos=2) == 2
            # publish() drives PUBLISH->PUBREC->PUBREL->PUBCOMP internally
            client.publish(topic, b"hello-qos2", qos=2)
            msg = sub.recv_message()
            assert (msg.topic, msg.payload, msg.qos) == (topic, b"hello-qos2", 2)
        finally:
            sub.disconnect()

    def test_retained_message_delivered_to_late_subscriber(self, broker, client):
        _, port = broker
        topic = _topic("t/retain")
        client.publish(topic, b"retained-payload", retain=True)
        late = MqttClient(port)
        try:
            late.subscribe(topic)
            msg = late.recv_message()
            assert msg.payload == b"retained-payload"
            assert msg.retain is True
        finally:
            # clear the retained message
            client.publish(topic, b"", retain=True)
            late.disconnect()

    def test_wildcard_plus_and_hash(self, broker, client):
        _, port = broker
        base = _topic("t/wild")
        sub = MqttClient(port)
        try:
            sub.subscribe(f"{base}/+/leaf")
            sub.subscribe(f"{base}/deep/#")
            client.publish(f"{base}/a/leaf", b"plus")
            assert sub.recv_message().payload == b"plus"
            client.publish(f"{base}/deep/x/y/z", b"hash")
            assert sub.recv_message().payload == b"hash"
            # non-matching topic must not be delivered
            client.publish(f"{base}/a/other", b"nope")
            with pytest.raises(TimeoutError):
                sub.recv_message(timeout=1.5)
        finally:
            sub.disconnect()

    def test_unsubscribe_stops_delivery(self, broker, client):
        _, port = broker
        topic = _topic("t/unsub")
        sub = MqttClient(port)
        try:
            sub.subscribe(topic)
            client.publish(topic, b"first")
            assert sub.recv_message().payload == b"first"
            sub.unsubscribe(topic)
            client.publish(topic, b"second")
            with pytest.raises(TimeoutError):
                sub.recv_message(timeout=1.5)
        finally:
            sub.disconnect()

    def test_will_message_on_unclean_disconnect(self, broker):
        _, port = broker
        topic = _topic("t/will")
        watcher = MqttClient(port)
        try:
            watcher.subscribe(topic)
            doomed = MqttClient(port, will=(topic, b"client-died", 0, False))
            assert doomed.connack_rc == 0
            doomed.close()  # TCP close without DISCONNECT -> broker publishes will
            msg = watcher.recv_message()
            assert (msg.topic, msg.payload) == (topic, b"client-died")
        finally:
            watcher.disconnect()

    def test_keepalive_pingreq_pingresp(self, client):
        client.ping()  # asserts PINGRESP internally

    def test_large_payload_roundtrip(self, broker, client):
        """100 KB payload exercises multi-byte remaining-length encoding."""
        _, port = broker
        topic = _topic("t/big")
        blob = os.urandom(100 * 1024)
        sub = MqttClient(port)
        try:
            sub.subscribe(topic, qos=1)
            client.publish(topic, blob, qos=1)
            msg = sub.recv_message(timeout=10)
            assert msg.payload == blob
        finally:
            sub.disconnect()


class TestSysTopics:
    def test_sys_version_matches_image_tag(self, broker):
        container, port = broker
        expected = image_version(container.image.tags[0] if container.image.tags else "")
        sub = MqttClient(port)
        try:
            sub.subscribe("$SYS/broker/version")
            msg = sub.recv_message()
            assert msg.retain is True
            assert msg.payload.decode() == f"mosquitto version {expected}"
        finally:
            sub.disconnect()

    def test_sys_hierarchy_has_multiple_topics(self, broker):
        _, port = broker
        sub = MqttClient(port)
        try:
            sub.subscribe("$SYS/#")
            seen = set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and len(seen) < 5:
                try:
                    seen.add(sub.recv_message(timeout=1).topic)
                except TimeoutError:
                    break
            assert len(seen) >= 5, f"expected >=5 $SYS topics, saw {sorted(seen)}"
            assert any(t.startswith("$SYS/broker/") for t in seen)
        finally:
            sub.disconnect()


AUTH_CONF = """listener 1883
allow_anonymous false
password_file /mosquitto/config/pwfile
"""

AUTH_USER = "testuser"
AUTH_PASS = "testpass"


@pytest.fixture(scope="module")
def auth_broker(docker_client, mosquitto_image):
    """Broker requiring password auth. The pwfile is generated at test time by
    mosquitto_passwd from the image under test (so the hash format always
    matches the broker version)."""
    tmpdir = tempfile.mkdtemp(prefix="sc-mosquitto-pw-")
    os.chmod(tmpdir, 0o777)  # image user (10001 or root) must be able to write
    docker_client.containers.run(
        mosquitto_image,
        entrypoint=["mosquitto_passwd"],
        command=["-b", "-c", "/pwout/pwfile", AUTH_USER, AUTH_PASS],
        volumes={tmpdir: {"bind": "/pwout", "mode": "rw"}},
        name=f"sc-mosquitto-test-pwgen-{time.time_ns()}",
        remove=True,
    )
    pwfile = os.path.join(tmpdir, "pwfile")
    assert os.path.exists(pwfile)
    os.chmod(pwfile, 0o644)
    container, port = run_mosquitto(
        docker_client,
        mosquitto_image,
        conf_text=AUTH_CONF,
        extra_mounts={pwfile: {"bind": "/mosquitto/config/pwfile", "mode": "ro"}},
    )
    try:
        rc = wait_for_connack(port)  # anonymous CONNECT -> CONNACK rc=5 once up
        assert rc is not None, "auth broker did not answer CONNECT within 30s"
        yield container, port
    finally:
        cleanup_container(container)


class TestAuth:
    def test_password_file_rejects_anonymous(self, auth_broker):
        _, port = auth_broker
        c = MqttClient(port)
        try:
            assert c.connack_rc == 5  # MQTT 3.1.1: not authorized
        finally:
            c.close()

    def test_password_file_rejects_wrong_password(self, auth_broker):
        _, port = auth_broker
        c = MqttClient(port, username=AUTH_USER, password="wrong-password")
        try:
            assert c.connack_rc in (4, 5)  # bad user/pass or not authorized
        finally:
            c.close()

    def test_password_file_accepts_valid_credentials(self, auth_broker):
        _, port = auth_broker
        c = MqttClient(port, username=AUTH_USER, password=AUTH_PASS)
        try:
            assert c.connack_rc == 0
            topic = _topic("t/auth")
            c.subscribe(topic)
            c.publish(topic, b"authed", qos=1)
            assert c.recv_message().payload == b"authed"
        finally:
            c.disconnect()


PERSIST_CONF = ANON_CONF + "persistence true\npersistence_location /mosquitto/data/\n"


class TestLifecycle:
    def test_persistence_across_restart_with_volume(self, docker_client, mosquitto_image):
        """Retained message must survive a broker restart when persistence is
        on and /mosquitto/data is a volume (saved to mosquitto.db on SIGTERM)."""
        volume = docker_client.volumes.create(name=f"sc-mosquitto-test-vol-{time.time_ns()}")
        mounts = {volume.name: {"bind": "/mosquitto/data", "mode": "rw"}}
        topic = _topic("t/persist")
        container = None
        try:
            container, port = run_mosquitto(
                docker_client, mosquitto_image, conf_text=PERSIST_CONF, extra_mounts=mounts
            )
            assert wait_for_connack(port) == 0
            c = MqttClient(port)
            c.publish(topic, b"survives-restart", qos=1, retain=True)
            c.disconnect()
            container.stop(timeout=10)  # SIGTERM -> broker saves mosquitto.db
            cleanup_container(container)
            container = None

            container, port = run_mosquitto(
                docker_client, mosquitto_image, conf_text=PERSIST_CONF, extra_mounts=mounts
            )
            assert wait_for_connack(port) == 0
            c = MqttClient(port)
            try:
                c.subscribe(topic)
                msg = c.recv_message()
                assert msg.payload == b"survives-restart"
                assert msg.retain is True
            finally:
                c.disconnect()
        finally:
            cleanup_container(container, volume=volume)

    def test_sigterm_graceful_shutdown(self, docker_client, mosquitto_image):
        container, port = run_mosquitto(docker_client, mosquitto_image, conf_text=ANON_CONF)
        try:
            assert wait_for_connack(port) == 0
            container.stop(timeout=10)  # SIGTERM, SIGKILL only after grace
            state = docker_client.api.inspect_container(container.id)["State"]
            assert state["Running"] is False
            assert state["ExitCode"] == 0, f"non-graceful exit: {state['ExitCode']}"
            assert "terminating" in container.logs().decode()
        finally:
            cleanup_container(container)

    def test_bundled_cli_clients_roundtrip(self, broker):
        """mosquitto_pub / mosquitto_sub shipped in the image work end-to-end."""
        container, port = broker
        topic = _topic("t/cli")
        result = {}

        def _sub():
            result["sub"] = container.exec_run(
                ["mosquitto_sub", "-t", topic, "-C", "1", "-W", "10"]
            )

        t = threading.Thread(target=_sub)
        t.start()
        time.sleep(1.0)  # let the subscription land
        exit_code, out = container.exec_run(
            ["mosquitto_pub", "-t", topic, "-m", "via-cli"]
        )
        assert exit_code == 0, out.decode()
        t.join(timeout=15)
        assert not t.is_alive(), "mosquitto_sub did not return"
        rc, output = result["sub"]
        assert rc == 0, output.decode()
        assert output.decode().strip() == "via-cli"
