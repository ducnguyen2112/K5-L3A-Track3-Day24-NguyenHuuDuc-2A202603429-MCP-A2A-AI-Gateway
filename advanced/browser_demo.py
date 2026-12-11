"""Capture real browser demos against the running local servers."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def artifacts() -> dict[str, str]:
    paths = [
        ROOT / name
        for name in (
            "submission/submission.zip",
            "results/runs.csv",
            "traces/trace.jsonl",
            "src/student_agent/workflow.py",
        )
    ]
    paths += sorted((ROOT / "outputs").glob("*.json"))
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def main(url: str, channel: str) -> None:
    directory = ROOT / "advanced/evidence"
    directory.mkdir(exist_ok=True)
    before = artifacts()
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel or None, headless=True)
        context = browser.new_context(
            viewport={"width": 1440, "height": 2000}, device_scale_factor=1
        )
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url + "/review", wait_until="networkidle")
        frame = page.frame_locator("#app")
        reviewed = []
        review_log = []
        for cid in ("L3A_MOCK_021", "L3A_MOCK_022", "L3A_MOCK_007"):
            # A fresh navigation also avoids stale cross-process iframe rasterization
            # when Edge takes multiple full-page screenshots in the same document.
            page.goto(url + "/review?case=" + cid, wait_until="networkidle")
            frame.locator(f"body[data-case-id='{cid}']").wait_for()
            child = page.frame(url=url + "/review/frame")
            child.wait_for_function("() => innerWidth > 900")
            # Let sandboxed-frame resizing reach the browser compositor before capture.
            child.evaluate(
                "() => new Promise(r => requestAnimationFrame(() => "
                "requestAnimationFrame(() => setTimeout(r, 250))))"
            )
            reviewed.append(cid)
            review_log.extend(page.evaluate("window.reviewedCases"))
            if cid == "L3A_MOCK_007":
                frame.locator("#reason").select_option("LOW_CONFIDENCE")
                frame.locator("#flag").click()
                frame.locator("#flag-status").filter(has_text="Flag saved").or_(
                    frame.locator("#flag-status").filter(has_text="Already flagged")
                ).wait_for()
                frame.locator("#flag").click()
                frame.locator("#flag-status").filter(has_text="Already flagged").wait_for()
            page.locator(".shell").screenshot(path=str(directory / f"review-{cid[-3:]}.png"))
        flags = page.locator("#flagged-count").inner_text()
        page.goto(url + "/", wait_until="networkidle")
        page.locator("#case option[value='L3A_MOCK_022']").wait_for(state="attached")
        attempts = []
        successful_events = None
        for index in range(30):
            page.click("#run")
            page.wait_for_function(
                "() => ['RUN_FINISHED','RUN_ERROR'].includes(window.demoEvents.at(-1)?.type)",
                timeout=120000,
            )
            page.locator("#run").wait_for(state="visible")
            page.wait_for_function("() => !document.getElementById('run').disabled")
            events = page.evaluate("window.demoEvents")
            retry_count = int(page.locator("#retries").inner_text())
            attempts.append(
                {"attempt": index + 1, "retries": retry_count, "terminal": events[-1]["type"]}
            )
            if events[-1]["type"] == "RUN_FINISHED" and retry_count > 0:
                successful_events = events
                break
        if successful_events is None:
            raise AssertionError("No successful real retry observed within 30 runs at fault=0.05")
        page.locator("[data-question='Hoàn bao nhiêu?']").click()
        page.wait_for_function(
            "() => window.demoEvents.filter(e => e.type === 'RUN_FINISHED').length === 2",
            timeout=15000,
        )
        page.locator("#chat").get_by_text("Recommended refund: 32.65 BRL.", exact=True).wait_for()
        page.locator(".feed-item.retry").first.scroll_into_view_if_needed()
        page.locator(".shell").screenshot(path=str(directory / "agui-live-retry-chat.png"))
        state = page.evaluate("window.streamState")
        final_events = page.evaluate("window.demoEvents")
        (directory / "agui-events.jsonl").write_text(
            "\n".join(json.dumps(e, ensure_ascii=False) for e in final_events) + "\n",
            encoding="utf-8",
        )
        # Check responsive layout without producing a second set of fabricated evidence.
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert not errors, errors
        context.close()
        browser.close()
    after = artifacts()
    assert before == after, "The bonus modified a graded artifact"
    proof = {
        "captured_at": datetime.now(UTC).isoformat(),
        "host": url,
        "browser_channel": channel,
        "fault_rate": 0.05,
        "reviewed_cases": reviewed,
        "review_navigation": review_log,
        "flags_shown": int(flags),
        "flag_idempotence_checked": True,
        "live_attempts": attempts,
        "live_case": state["output"]["case_id"],
        "live_status": state["status"],
        "refund_brl": state["output"]["financial_resolution"]["recommended_refund_brl"],
        "workflow_event_count": len(state["timeline"]),
        "browser_errors": errors,
        "graded_artifacts_unchanged": before == after,
        "artifact_sha256": before,
    }
    (directory / "demo-proof.json").write_text(
        json.dumps(proof, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in proof.items() if k != "artifact_sha256"}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8024")
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    main(args.url, args.channel)
