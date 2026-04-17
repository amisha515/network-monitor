from __future__ import annotations

import json
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"


def run_command(command: list[str]) -> str:
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return completed.stdout


def parse_typeperf_header(header: str) -> tuple[str, str]:
    match = re.search(r"Network Interface\((.*?)\)\\(.+)$", header)
    if not match:
        raise ValueError(f"Unsupported counter header: {header}")
    return match.group(1), match.group(2)


def safe_float(raw: str) -> float:
    raw = raw.strip().strip('"')
    if raw in {"", "-1", "N/A"}:
        return 0.0
    try:
        return float(raw)
    except ValueError:
        return 0.0


def csv_split(line: str) -> list[str]:
    values = []
    current = []
    in_quotes = False
    for char in line.strip():
        if char == '"':
            in_quotes = not in_quotes
            continue
        if char == "," and not in_quotes:
            values.append("".join(current))
            current = []
            continue
        current.append(char)
    values.append("".join(current))
    return values


@dataclass
class InterfaceSnapshot:
    key: str
    name: str
    alias: str
    state: str
    kind: str
    ipv4: str | None = None
    gateway: str | None = None
    dns_servers: list[str] = field(default_factory=list)
    received_per_sec: float = 0.0
    sent_per_sec: float = 0.0
    total_per_sec: float = 0.0
    packets_per_sec: float = 0.0
    current_bandwidth: float = 0.0
    utilization: float = 0.0
    peak_total_per_sec: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "alias": self.alias,
            "state": self.state,
            "kind": self.kind,
            "ipv4": self.ipv4,
            "gateway": self.gateway,
            "dnsServers": self.dns_servers,
            "receivedPerSec": self.received_per_sec,
            "sentPerSec": self.sent_per_sec,
            "totalPerSec": self.total_per_sec,
            "packetsPerSec": self.packets_per_sec,
            "currentBandwidth": self.current_bandwidth,
            "utilization": self.utilization,
            "peakTotalPerSec": self.peak_total_per_sec,
        }


class NetworkCollector:
    COUNTERS = [
        r"\Network Interface(*)\Bytes Received/sec",
        r"\Network Interface(*)\Bytes Sent/sec",
        r"\Network Interface(*)\Current Bandwidth",
        r"\Network Interface(*)\Packets/sec",
    ]

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: list[dict[str, Any]] = []
        self._latest: dict[str, Any] = self._empty_payload()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []
        self._stop = threading.Event()
        self._metadata = self._load_metadata()
        self._thread = threading.Thread(target=self._run, name="network-collector", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._latest))

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._lock:
            self._subscribers.append(q)
            q.put_nowait(json.loads(json.dumps(self._latest)))
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _notify(self, payload: dict[str, Any]) -> None:
        with self._lock:
            stale: list[queue.Queue[dict[str, Any]]] = []
            for subscriber in self._subscribers:
                try:
                    subscriber.put_nowait(payload)
                except queue.Full:
                    stale.append(subscriber)
            for subscriber in stale:
                self._subscribers.remove(subscriber)

    def _empty_payload(self) -> dict[str, Any]:
        return {
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "summary": {
                "interfaceCount": 0,
                "activeCount": 0,
                "aggregateReceivedPerSec": 0.0,
                "aggregateSentPerSec": 0.0,
                "aggregateTotalPerSec": 0.0,
                "peakTotalPerSec": 0.0,
            },
            "interfaces": [],
            "history": [],
            "projectNotes": [
                "Real Windows network interfaces detected from system performance counters.",
                "Throughput is streamed live with bytes received, bytes sent, packets/sec, and utilization.",
                "Dashboard focuses on current networking visibility and monitoring trends for a demo-ready CN project.",
            ],
        }

    def _run(self) -> None:
        command = ["typeperf", *self.COUNTERS, "-si", "1"]
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        headers: list[str] | None = None
        try:
            while not self._stop.is_set():
                if process.stdout is None:
                    break
                raw_line = process.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.strip()
                if not line or line.startswith("Exiting"):
                    continue
                columns = csv_split(line)
                if columns and columns[0] == "(PDH-CSV 4.0)":
                    headers = columns[1:]
                    continue
                if headers is None or len(columns) < len(headers) + 1:
                    continue
                sample = self._build_sample(headers, columns[1:])
                if sample:
                    self._store(sample)
        finally:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()

    def _build_sample(self, headers: list[str], values: list[str]) -> dict[str, Any]:
        interfaces: dict[str, InterfaceSnapshot] = {}
        for header, raw_value in zip(headers, values):
            description, metric = parse_typeperf_header(header)
            meta = self._metadata.get(description, {})
            interface = interfaces.setdefault(
                description,
                InterfaceSnapshot(
                    key=re.sub(r"[^a-z0-9]+", "-", description.lower()).strip("-"),
                    name=description,
                    alias=meta.get("alias", description),
                    state=meta.get("state", "Unknown"),
                    kind=meta.get("kind", "Dedicated"),
                    ipv4=meta.get("ipv4"),
                    gateway=meta.get("gateway"),
                    dns_servers=meta.get("dns_servers", []),
                ),
            )
            value = safe_float(raw_value)
            if metric == "Bytes Received/sec":
                interface.received_per_sec = value
            elif metric == "Bytes Sent/sec":
                interface.sent_per_sec = value
            elif metric == "Current Bandwidth":
                interface.current_bandwidth = value
            elif metric == "Packets/sec":
                interface.packets_per_sec = value

        snapshots = []
        aggregate_received = 0.0
        aggregate_sent = 0.0
        aggregate_total = 0.0

        for interface in interfaces.values():
            interface.total_per_sec = interface.received_per_sec + interface.sent_per_sec
            if interface.current_bandwidth > 0:
                interface.utilization = min(
                    100.0,
                    (interface.total_per_sec * 8 / interface.current_bandwidth) * 100,
                )
            interface.peak_total_per_sec = max(interface.peak_total_per_sec, interface.total_per_sec)
            aggregate_received += interface.received_per_sec
            aggregate_sent += interface.sent_per_sec
            aggregate_total += interface.total_per_sec
            snapshots.append(interface.as_dict())

        snapshots.sort(key=lambda item: item["totalPerSec"], reverse=True)

        now = time.time()
        history_point = {
            "timestamp": int(now * 1000),
            "receivedPerSec": aggregate_received,
            "sentPerSec": aggregate_sent,
            "totalPerSec": aggregate_total,
        }
        return {
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "summary": {
                "interfaceCount": len(snapshots),
                "activeCount": sum(1 for item in snapshots if item["totalPerSec"] > 1),
                "aggregateReceivedPerSec": aggregate_received,
                "aggregateSentPerSec": aggregate_sent,
                "aggregateTotalPerSec": aggregate_total,
                "peakTotalPerSec": max((item["peakTotalPerSec"] for item in snapshots), default=0.0),
            },
            "interfaces": snapshots,
            "historyPoint": history_point,
        }

    def _store(self, payload: dict[str, Any]) -> None:
        with self._lock:
            history_point = payload.pop("historyPoint")
            self._history.append(history_point)
            self._history = self._history[-45:]
            payload["history"] = list(self._history)
            payload["projectNotes"] = [
                "Real-time counters come from Windows Performance Monitor (typeperf), not mock data.",
                "Each interface card reports receive, send, total throughput, packets/sec, and estimated utilization.",
                "This demo highlights live monitoring, interface analysis, and practical network observability.",
            ]
            self._latest = payload
        self._notify(self.snapshot())

    def _load_metadata(self) -> dict[str, dict[str, Any]]:
        aliases = self._read_interface_aliases()
        config = self._read_ipconfig()
        metadata: dict[str, dict[str, Any]] = {}
        for description, details in config.items():
            combined = dict(details)
            combined.update(aliases.get(details.get("alias", ""), {}))
            metadata[description] = combined
        return metadata

    def _read_interface_aliases(self) -> dict[str, dict[str, Any]]:
        try:
            output = run_command(["netsh", "interface", "show", "interface"])
        except Exception:
            return {}

        aliases: dict[str, dict[str, Any]] = {}
        lines = [line.rstrip() for line in output.splitlines() if line.strip()]
        for line in lines:
            if line.startswith("Admin State") or line.startswith("-"):
                continue
            parts = re.split(r"\s{2,}", line.strip())
            if len(parts) != 4:
                continue
            aliases[parts[3]] = {"state": parts[1], "kind": parts[2], "alias": parts[3]}
        return aliases

    def _read_ipconfig(self) -> dict[str, dict[str, Any]]:
        try:
            output = run_command(["ipconfig", "/all"])
        except Exception:
            return {}

        info: dict[str, dict[str, Any]] = {}
        current: dict[str, Any] | None = None
        current_key: str | None = None

        for raw_line in output.splitlines():
            line = raw_line.rstrip()
            stripped = line.strip()
            if not stripped:
                continue

            header_match = re.match(r"^[A-Za-z].* adapter (.*):$", stripped, re.IGNORECASE)
            if header_match:
                if current and current.get("description"):
                    info[current["description"]] = current
                current = {"alias": header_match.group(1).strip(), "dns_servers": []}
                current_key = None
                continue

            if current is None:
                continue

            if ":" in stripped:
                key, value = stripped.split(":", 1)
                current_key = key.strip().lower()
                cleaned = value.strip()
                if current_key.startswith("description"):
                    current["description"] = cleaned
                elif current_key.startswith("ipv4 address"):
                    current["ipv4"] = cleaned.replace("(Preferred)", "").strip()
                elif current_key.startswith("default gateway"):
                    current["gateway"] = cleaned or None
                elif current_key.startswith("dns servers"):
                    if cleaned:
                        current["dns_servers"].append(cleaned)
                elif current_key.startswith("media state"):
                    current["state"] = "Disconnected" if "disconnected" in cleaned.lower() else current.get("state", "Connected")
            elif current_key and current_key.startswith("dns servers"):
                current["dns_servers"].append(stripped)

        if current and current.get("description"):
            info[current["description"]] = current
        return info


class RequestHandler(BaseHTTPRequestHandler):
    collector: NetworkCollector

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/snapshot":
            self._send_json(self.collector.snapshot())
            return
        if parsed.path == "/events":
            self._stream_events()
            return
        self._serve_static(parsed.path)

    def _serve_static(self, path: str) -> None:
        if path in {"/", ""}:
            path = "/index.html"
        file_path = (STATIC_DIR / path.lstrip("/")).resolve()
        if not str(file_path).startswith(str(STATIC_DIR.resolve())) or not file_path.exists():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return

        content_type = "text/plain; charset=utf-8"
        if file_path.suffix == ".html":
            content_type = "text/html; charset=utf-8"
        elif file_path.suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif file_path.suffix == ".js":
            content_type = "application/javascript; charset=utf-8"

        content = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream_events(self) -> None:
        subscriber = self.collector.subscribe()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            while True:
                payload = subscriber.get(timeout=15)
                message = f"data: {json.dumps(payload)}\n\n".encode("utf-8")
                self.wfile.write(message)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, queue.Empty):
            pass
        finally:
            self.collector.unsubscribe(subscriber)

    def log_message(self, format: str, *args: Any) -> None:
        return


def create_server(host: str = "127.0.0.1", port: int = 8000) -> tuple[ThreadingHTTPServer, NetworkCollector]:
    collector = NetworkCollector()
    collector.start()
    RequestHandler.collector = collector
    server = ThreadingHTTPServer((host, port), RequestHandler)
    return server, collector


def main() -> None:
    server, collector = create_server()
    print("Bandwidth monitor running at http://127.0.0.1:8000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        collector.stop()
        server.server_close()


if __name__ == "__main__":
    main()
