"""Measure the page timings required by NFR-5.1.1 and NFR-5.1.2.

The script logs in as a consumer against a running Tarladan Teslim instance,
discovers the open harvest list and order page, then prints Markdown tables
that can be copied into docs/tests/performans-olcumleri.md.

NFR-5.1.1: harvest list, order page and Siparişlerim average below 3 seconds.
NFR-5.1.2: 10 concurrent requests, at least 95% answered within 1 second.
NFR-5.1.3: run the same measurement after ``make demo-seed ARGS=--bulk`` with
bulk data (100+ harvest lists and 1,000+ orders).
"""

import argparse
import asyncio
import os
import re
import statistics
import sys
import time
from dataclasses import dataclass

import httpx

PAGE_LOAD_TARGET_SECONDS = 3.0
CONCURRENT_TARGET_SECONDS = 1.0


@dataclass(slots=True)
class PageMeasurement:
    label: str
    path: str
    runs_ms: list[float]
    concurrent_ms: list[float]

    @property
    def average_ms(self) -> float:
        return statistics.mean(self.runs_ms)

    @property
    def max_ms(self) -> float:
        return max(self.runs_ms)

    @property
    def concurrent_under_target_pct(self) -> float:
        if not self.concurrent_ms:
            return 0.0
        under = sum(1 for value in self.concurrent_ms if value / 1000 <= CONCURRENT_TARGET_SECONDS)
        return under / len(self.concurrent_ms) * 100


def _csrf(html: str) -> str:
    match = re.search(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"', html)
    if match is None:
        raise RuntimeError("Login page did not contain a CSRF token.")
    return match.group(1)


async def _login(client: httpx.AsyncClient, *, email: str, password: str) -> None:
    page = await client.get("/login")
    page.raise_for_status()
    response = await client.post(
        "/login",
        data={
            "email": email,
            "password": password,
            "csrf_token": _csrf(page.text),
        },
        follow_redirects=False,
    )
    if response.status_code != 303:
        raise RuntimeError(
            f"Login failed for {email!r}: HTTP {response.status_code}. "
            "Check --email/--password and the demo seed."
        )


def _first_match(pattern: str, html: str, description: str) -> str:
    match = re.search(pattern, html)
    if match is None:
        raise RuntimeError(
            f"Could not discover {description}. Run `make demo-seed` and make sure "
            "the demo harvest list is open, or pass the page explicitly."
        )
    return match.group(1)


async def _discover_pages(client: httpx.AsyncClient) -> dict[str, str]:
    orders_path = "/orders"

    groups_page = await client.get("/groups")
    groups_page.raise_for_status()
    group_path = _first_match(r'href="(/groups/\d+)"', groups_page.text, "a group")

    group_page = await client.get(group_path)
    group_page.raise_for_status()
    lists_path = f"{group_path}/harvest-lists"

    lists_page = await client.get(lists_path)
    lists_page.raise_for_status()
    list_path = _first_match(r'href="(/harvest-lists/\d+)"', lists_page.text, "a harvest list")

    list_page = await client.get(list_path)
    list_page.raise_for_status()
    order_path = _first_match(
        r'href="(/harvest-lists/\d+/order)"', list_page.text, "an open order link"
    )

    return {
        "Hasat listesi": list_path,
        "Ön sipariş ver": order_path,
        "Siparişlerim": orders_path,
    }


async def _timed_get(client: httpx.AsyncClient, path: str) -> float:
    start = time.perf_counter()
    response = await client.get(path)
    elapsed = time.perf_counter() - start
    if response.status_code != 200:
        raise RuntimeError(f"GET {path} returned HTTP {response.status_code}")
    return elapsed


async def _measure_page(
    client: httpx.AsyncClient,
    *,
    label: str,
    path: str,
    runs: int,
) -> PageMeasurement:
    runs_ms = [round(await _timed_get(client, path) * 1000, 1) for _ in range(runs)]
    return PageMeasurement(label=label, path=path, runs_ms=runs_ms, concurrent_ms=[])


async def _measure_concurrent(
    *,
    base_url: str,
    cookies: dict[str, str],
    path: str,
    concurrency: int,
    timeout: float,
) -> list[float]:
    async def one_request() -> float:
        async with httpx.AsyncClient(
            base_url=base_url,
            cookies=cookies,
            timeout=timeout,
            follow_redirects=False,
        ) as request_client:
            return round(await _timed_get(request_client, path) * 1000, 1)

    return list(await asyncio.gather(*(one_request() for _ in range(concurrency))))


async def _run(args: argparse.Namespace) -> list[PageMeasurement]:
    email = args.email or os.environ.get("DEMO_EMAIL", "demo-tuketici1@example.com")
    password = args.password or os.environ.get("DEMO_PASSWORD", "").strip()
    if not password:
        raise RuntimeError("Set --password or DEMO_PASSWORD.")

    async with httpx.AsyncClient(
        base_url=args.base_url,
        timeout=args.timeout,
        follow_redirects=False,
    ) as client:
        await _login(client, email=email, password=password)
        pages = await _discover_pages(client)
        cookies = {cookie.name: cookie.value for cookie in client.cookies.jar}

        measurements = []
        for label, path in pages.items():
            measurement = await _measure_page(
                client,
                label=label,
                path=path,
                runs=args.runs,
            )
            measurement.concurrent_ms = await _measure_concurrent(
                base_url=args.base_url,
                cookies=cookies,
                path=path,
                concurrency=args.concurrency,
                timeout=args.timeout,
            )
            measurements.append(measurement)
    return measurements


def _print_markdown(measurements: list[PageMeasurement], args: argparse.Namespace) -> None:
    print("## Sayfa yükleme süreleri (NFR-5.1.1 / NFR-5.1.3)")
    print()
    print(f"Ortalama {args.runs} ölçüm; hedef ortalama < {PAGE_LOAD_TARGET_SECONDS:.0f} sn.")
    print()
    print("| Sayfa | Yol | Çalıştırmalar (ms) | Ortalama (ms) | En yüksek (ms) | Hedef |")
    print("| --- | --- | --- | ---: | ---: | --- |")
    for item in measurements:
        status = "Karşılandı" if item.average_ms / 1000 < PAGE_LOAD_TARGET_SECONDS else "AŞILDI"
        runs_text = ", ".join(f"{value:.1f}" for value in item.runs_ms)
        print(
            f"| {item.label} | `{item.path}` | {runs_text} | {item.average_ms:.1f} | "
            f"{item.max_ms:.1f} | {status} |"
        )

    print()
    print("## Eşzamanlı istekler (NFR-5.1.2)")
    print()
    print(
        f"Her sayfa için {args.concurrency} eşzamanlı istek; hedef en az %95 yanıt "
        f"≤ {CONCURRENT_TARGET_SECONDS:.0f} sn."
    )
    print()
    print("| Sayfa | İstek | 1 sn altında | Ortalama (ms) | En yüksek (ms) | Hedef |")
    print("| --- | ---: | ---: | ---: | ---: | --- |")
    for item in measurements:
        status = "Karşılandı" if item.concurrent_under_target_pct >= 95 else "AŞILDI"
        print(
            f"| {item.label} | {len(item.concurrent_ms)} | "
            f"{item.concurrent_under_target_pct:.1f}% | "
            f"{statistics.mean(item.concurrent_ms):.1f} | "
            f"{max(item.concurrent_ms):.1f} | {status} |"
        )
    print()
    print("Ölçüm tabanı: `" + args.base_url.rstrip("/") + "`")


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure NFR-5.1.1 and NFR-5.1.2 page timings.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default=None)
    parser.add_argument("--password", default=None)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.concurrency < 1:
        parser.error("--concurrency must be at least 1")

    try:
        measurements = asyncio.run(_run(args))
    except (httpx.HTTPError, RuntimeError) as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1

    _print_markdown(measurements, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
