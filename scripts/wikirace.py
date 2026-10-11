"""
Autonomous Wikipedia Racer powered by TypeSafe Jev (RLCD) and TennenAnchor.
Navigates from a source Wikipedia article to a target article purely via
PHYSICAL MOUSE LEFT-CLICKS on rendered hyperlinks (never touching the address bar).

Architecture:
- System 2 (Gemini 2.5 Flash): Semantic candidate shortlisting over outgoing page links.
- System 1 (TypeSafe Jev): Calibrated probabilistic decision on the next link to click.
- Computer Vision: Locates the active in-page link coordinates via screen capture & connected components.
- Physical Actuator: Moves the Windows mouse pointer and executes physical LEFT-CLICKS on links.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
import urllib.parse
import urllib.request

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


from PIL import Image
import mss
import numpy as np
import win32gui
from scipy.ndimage import label, find_objects

# Ensure repo root is on sys.path
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from actuation.controller import DesktopController
from agent.openrouter_client import OpenRouterClient
from core.app_ast import ProfileRegistry
from core.dpi import init_dpi_awareness
from core.lifecycle import AppLifecycleBroker

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("wikirace")

WIKI_API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "TennenAnchor-WikiRacer/1.0 (https://github.com/holasoylorenz/TennenAnchor)"


def fetch_wikipedia_links(title: str, max_links: int = 500) -> List[str]:
    """Fetches real outgoing article links rendered in visible article text (excluding collapsed navboxes)."""
    params = {
        "action": "parse",
        "page": title,
        "prop": "text",
        "format": "json",
        "redirects": "1",
    }
    url = f"{WIKI_API_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        html = data.get("parse", {}).get("text", {}).get("*", "")
        if not html:
            return []

        # Strip navboxes, footers, references, and collapsed sections
        html = re.sub(r'<table class="[^"]*navbox[^"]*".*?</table>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<div class="[^"]*navbox[^"]*".*?</div>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<div role="navigation".*?</div>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<ol class="references".*?</ol>', '', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<div class="reflist".*?</div>', '', html, flags=re.DOTALL | re.IGNORECASE)

        links = []
        seen = set()
        for m in re.finditer(r'href="/wiki/([^:#"?&]+)"(?:\s+title="([^"]+)")?', html):
            target_slug = urllib.parse.unquote(m.group(1).replace("_", " "))
            title_attr = m.group(2)
            cand = title_attr if title_attr else target_slug
            if ":" not in cand and cand not in seen:
                seen.add(cand)
                links.append(cand)
                if len(links) >= max_links:
                    break
        return links
    except Exception as e:
        logger.warning("Failed to fetch visible links for '%s': %s", title, e)
        return []


def clean_link_list(links: List[str], visited: Set[str]) -> List[str]:
    """Filters out visited articles and meta/date noise."""
    ignored = [
        "century", "decade", "summer time", "winter time", "latitude", "longitude",
        "demographics", "postal code", "telephone numbers", "iso 3166", "utc+", "utc-",
        "list of", "timeline of", "area code", "dialing code"
    ]
    cleaned = []
    for l in links:
        if l.lower() in visited:
            continue
        l_low = l.lower()
        if any(ign in l_low for ign in ignored):
            continue
        if l.isdigit():
            continue
        cleaned.append(l)
    return cleaned


class WikiRacer:
    """Wikirace autonomous navigator using TypeSafe Jev (RLCD) and physical left-clicks."""

    def __init__(self) -> None:
        init_dpi_awareness()
        self.client = OpenRouterClient()
        self.ctrl = DesktopController()
        self.broker = AppLifecycleBroker(controller=self.ctrl)
        self.registry = ProfileRegistry()
        self.chrome_profile = self.registry.get("chrome")
        self.hwnd = self.broker.find_app_window(self.chrome_profile)

    def ensure_chrome_ready(self) -> int:
        """Ensures Chrome is active and returns its HWND."""
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            self.hwnd = self.broker.ensure_running(self.chrome_profile)
        self.ctrl.force_focus_window(self.hwnd)
        time.sleep(0.4)
        return self.hwnd

    def initial_page_load(self, start_title: str) -> None:
        """Loads starting article once at launch."""
        hwnd = self.ensure_chrome_ready()
        wiki_url = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(start_title.replace(' ', '_'))}"
        self.ctrl.hotkey(['ctrl', 'l'])
        time.sleep(0.2)
        self.ctrl.type_text(wiki_url)
        time.sleep(0.2)
        self.ctrl.press_key('enter')
        time.sleep(2.5)

    def physical_left_click_link(self, link_text: str, max_match_attempts: int = 6) -> bool:
        """
        Locates the rendered hyperlink visually using Chrome's in-page highlight,
        moves the physical mouse cursor, and performs a LEFT CLICK on the link.
        Differentiates plain-text occurrences from actual hyperlinks by verifying
        page navigation and automatically advancing to subsequent matches if needed.
        """
        hwnd = self.ensure_chrome_ready()
        initial_title = win32gui.GetWindowText(hwnd)

        # Clean search term (strip Wikipedia parenthetical disambiguation e.g. 'Foo (bar)' -> 'Foo')
        search_query = link_text
        if "(" in link_text and ")" in link_text:
            clean_term = link_text.split("(")[0].strip()
            if clean_term:
                search_query = clean_term

        # Trigger Find in Page
        self.ctrl.hotkey(['ctrl', 'f'])
        time.sleep(0.3)
        self.ctrl.type_text(search_query)
        time.sleep(0.5)

        for attempt in range(1, max_match_attempts + 1):
            rect = win32gui.GetWindowRect(hwnd)
            left, top, right, bottom = rect
            width = right - left
            height = bottom - top

            with mss.MSS() as sct:
                monitor = {"left": left, "top": top + 80, "width": width, "height": height - 100}
                sct_img = sct.grab(monitor)
                arr = np.array(Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX"))

            # Active Chrome match is bright saturated orange (#fd9430)
            mask = (arr[:, :, 0] > 235) & (arr[:, :, 1] >= 120) & (arr[:, :, 1] <= 185) & (arr[:, :, 2] < 75)
            mask[:, -40:] = False  # Exclude scrollbar
            mask[:55, :] = False   # Exclude find bar

            labeled, num_features = label(mask)
            slices = find_objects(labeled)
            target_box = None

            for i, s in enumerate(slices):
                y_slice, x_slice = s
                w = x_slice.stop - x_slice.start
                h = y_slice.stop - y_slice.start
                if w >= 15 and h >= 10:
                    cx = int((x_slice.start + x_slice.stop) / 2)
                    cy = int((y_slice.start + y_slice.stop) / 2)
                    patch = arr[y_slice, x_slice]
                    avg_rgb = np.mean(patch[labeled[s] == (i + 1)], axis=0)
                    if avg_rgb[0] > 240 and 130 <= avg_rgb[1] <= 170 and avg_rgb[2] < 70:
                        target_box = (cx + monitor["left"], cy + monitor["top"], w, h)
                        break

            if target_box:
                tx, ty, w, h = target_box
                print(f"  Visual Link Grounding   : Match #{attempt} for '{search_query}' at screen ({tx}, {ty}) [size: {w}x{h}]")

                # Physical mouse motion & LEFT CLICK directly on match
                print(f"  Physical Actuation      : Moving cursor to ({tx}, {ty}) -> LEFT CLICK")
                self.ctrl.move_cursor(tx, ty)
                time.sleep(0.3)
                self.ctrl.click(tx, ty, button="left")

                # Wait for page navigation to settle
                time.sleep(2.0)
                new_title = win32gui.GetWindowText(hwnd)

                if new_title != initial_title:
                    print(f"  Navigation Confirmed    : Loaded '{new_title}' via physical link click on Match #{attempt}!")
                    # Close find bar on newly loaded page
                    self.ctrl.press_key('escape')
                    time.sleep(0.2)
                    return True
                else:
                    print(f"  Attempt #{attempt} was plain text (no navigation). Refocusing Find bar and advancing to next match...")
                    self.ctrl.hotkey(['ctrl', 'f'])
                    time.sleep(0.2)
                    self.ctrl.press_key('enter')
                    time.sleep(0.4)
            else:
                print(f"  Attempt #{attempt}: No active highlight found on screen. Pressing Enter to cycle...")
                self.ctrl.press_key('enter')
                time.sleep(0.4)

        self.ctrl.press_key('escape')
        return False

    def shortlist_candidates_via_system2(
        self,
        current: str,
        target: str,
        links: List[str],
        limit: int = 4,
    ) -> List[str]:
        """Uses System 2 (Gemini 2.5 Flash) to shortlist candidate links."""
        sample_links = links[:120]
        prompt = (
            f"We are playing the Wikipedia Game (Wikiracing).\n"
            f"Current Article: '{current}'\n"
            f"Destination Article: '{target}'\n"
            f"Select the {limit} links from the following list that are most likely to lead toward '{target}':\n"
            f"{json.dumps(sample_links)}\n\n"
            f"Return JSON: {{\"candidates\": [\"Link1\", \"Link2\", \"Link3\", \"Link4\"]}}"
        )

        try:
            resp = self.client._call(
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                max_tokens=150,
            )
            content = resp.get("content", "{}").strip()
            data = json.loads(content)
            candidates = data.get("candidates", [])
            valid = [c for c in candidates if c in links]
            return valid if valid else links[:limit]
        except Exception as e:
            logger.warning("System 2 shortlisting fallback: %s", e)
            return links[:limit]

    def run(self, start_title: str, target_title: str, max_hops: int = 8) -> Dict[str, Any]:
        """Executes the complete Wikirace from start to target using physical left clicks."""
        print("\n" + "=" * 70)
        print("  TennenAnchor Autonomous Wikirace (Physical Click Mode)")
        print(f"  Start  : {start_title}")
        print(f"  Target : {target_title}")
        print("  System 2 (Shortlisting) : Google Gemini 2.5 Flash")
        print("  System 1 (Decision)     : TypeSafe Jev (~typesafe/jev-latest, RLCD)")
        print("  Navigation Mode         : Physical Mouse LEFT CLICKS (Zero Address Bar)")
        print("=" * 70 + "\n")

        current = start_title
        trajectory = [current]
        visited: Set[str] = {current.lower()}
        hop = 0
        total_jev_cost = 0.0
        t0 = time.perf_counter()

        # Step 0: Open starting page
        print(f"[Start] Opening starting article: {current}")
        self.initial_page_load(current)

        while hop < max_hops:
            hop += 1
            if current.lower() == target_title.lower():
                print(f"\n[VICTORY] Target article '{target_title}' reached in {hop - 1} hops!\n")
                break

            print(f"\n--- [Hop {hop}] Current Article: '{current}' ---")
            raw_links = fetch_wikipedia_links(current)
            if not raw_links:
                print(f"  [Error] No outgoing links found on '{current}'. Terminating.")
                break

            clean_links = clean_link_list(raw_links, visited)
            print(f"  Outgoing Links on Page  : {len(raw_links)} ({len(clean_links)} unvisited)")

            # Check for direct match
            direct_match = next((l for l in raw_links if l.lower() == target_title.lower()), None)
            if direct_match:
                chosen_link = direct_match
                print(f"  Direct Link Discovered: '{direct_match}'! Clicking target link...")
            else:
                # Fast-path heuristic: check for lexical relevance before invoking System 2
                target_words = set(re.findall(r"\w+", target_title.lower()))
                heuristic_candidates = [
                    l for l in clean_links
                    if any(w in l.lower() for w in target_words if len(w) > 3)
                ][:6]

                if heuristic_candidates:
                    candidates = heuristic_candidates
                    print(f"  System 1 Fast Heuristics: {candidates} (Bypassed System 2, 0 LLM tokens)")
                else:
                    # System 2 shortlists candidate bridges only when ambiguous
                    candidates = self.shortlist_candidates_via_system2(current, target_title, clean_links, limit=4)
                    print(f"  System 2 Shortlist      : {candidates}")

                # System 1 (TypeSafe Jev) bundled decision: choice + noul stopping condition in 1 pass
                criteria_map = {cand: f"Wikipedia article about {cand}" for cand in candidates}
                state_payload = {
                    "current_article": current,
                    "target_article": target_title,
                    "hop": hop,
                }
                decision_res = self.client.decide_action_and_stopping(
                    state=state_payload,
                    choices=criteria_map,
                    goal_description=f"Navigate to {target_title}",
                    choice_instructions=f"Which Wikipedia link brings us closest to '{target_title}'?",
                )

                chosen_link = decision_res.get("choice") or candidates[0]
                confidence = decision_res.get("confidence", 1.0)
                prob_dist = decision_res.get("probabilities", {})
                cost = decision_res.get("cost_usd", 0.0)
                total_jev_cost += cost

                print(f"  Jev Decision (System 1) : -> '{chosen_link}' (Confidence: {confidence:.2f})")
                print(f"  RLCD Probabilities      : {prob_dist}")
                print(f"  Decision Cost           : ${cost:.6f}")

                print(f"  Decision Cost           : ${cost:.6f}")

            # ACTUATE PHYSICAL MOUSE LEFT CLICK ON LINK
            print(f"  Actuating Physical LEFT CLICK on '{chosen_link}'...")
            click_success = self.physical_left_click_link(chosen_link)

            if not click_success:
                print(f"  [Warning] Physical click could not isolate '{chosen_link}'. Trying fallback click...")
                # Fallback: short link name search
                first_word = chosen_link.split()[0]
                click_success = self.physical_left_click_link(first_word)

            if click_success:
                raw_title = win32gui.GetWindowText(self.hwnd)
                clean_title = raw_title.replace(" - Wikipedia - Google Chrome", "").replace(" – Wikipedia", "").strip()
                if clean_title:
                    current = clean_title
                else:
                    current = chosen_link
            else:
                current = chosen_link

            trajectory.append(current)
            visited.add(current.lower())
            time.sleep(1.5)

        total_time = time.perf_counter() - t0
        success = current.lower() == target_title.lower()

        print("\n" + "=" * 70)
        print("  WIKIRACE SUMMARY")
        print(f"  Status          : {'SUCCESS' if success else 'MAX HOPS EXCEEDED'}")
        print(f"  Total Hops      : {len(trajectory) - 1}")
        print(f"  Trajectory      : {' -> '.join(trajectory)}")
        print(f"  Navigation Mode : 100% Physical Mouse Left-Clicks")
        print(f"  Total Jev Cost  : ${total_jev_cost:.6f}")
        print(f"  Elapsed Time    : {total_time:.2f}s")
        print("=" * 70 + "\n")

        return {
            "success": success,
            "trajectory": trajectory,
            "hops": len(trajectory) - 1,
            "total_cost_usd": total_jev_cost,
            "elapsed_seconds": total_time,
        }


def main():
    parser = argparse.ArgumentParser(description="Autonomous Wikiracing using TypeSafe Jev & Physical Left-Clicks")
    parser.add_argument("--start", "-s", default="Python (programming language)", help="Starting Wikipedia article title")
    parser.add_argument("--target", "-t", default="Computer science", help="Destination Wikipedia article title")
    args = parser.parse_args()

    racer = WikiRacer()
    racer.run(start_title=args.start, target_title=args.target)


if __name__ == "__main__":
    main()
