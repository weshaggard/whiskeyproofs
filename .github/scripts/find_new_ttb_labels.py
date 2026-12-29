#!/usr/bin/env python3
"""Search the TTB COLA registry for new or unfinished whiskey labels."""

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
import urllib3
from bs4 import BeautifulSoup

from label_state import legacy_ids, needs_processing, pending_ids


@dataclass
class SearchResult:
    ids: list[str] = field(default_factory=list)
    pages: int = 0
    error: str | None = None

    @property
    def status(self):
        if self.error is None:
            return "complete"
        return "partial" if self.pages else "failed"


class TTBLabelFinder:
    SEARCH_URL = "https://ttbonline.gov/colasonline/publicSearchColasBasicProcess.do?action=search"
    DETAIL_URL = "https://www.ttbonline.gov/colasonline/viewColaDetails.do?action=publicFormDisplay&ttbid="
    NEXT_PAGE_URL = "https://ttbonline.gov/colasonline/publicPageBasicCola.do?action=page&pgfcn=nextset"
    MAX_PAGES = 100

    def __init__(self, verbose=False):
        self.verbose = verbose
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
        # Preserve the existing registry certificate workaround.
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def search_ttb_registry(self, date_from, date_to, origin_code="", class_type_from="100", class_type_to="150"):
        form_data = {
            "searchCriteria.dateCompletedFrom": date_from,
            "searchCriteria.dateCompletedTo": date_to,
            "searchCriteria.productOrFancifulName": "",
            "searchCriteria.productNameSearchType": "E",
            "searchCriteria.classTypeFrom": class_type_from,
            "searchCriteria.classTypeTo": class_type_to,
            "searchCriteria.originCode": origin_code,
        }
        result = SearchResult()
        seen = set()
        reported_total = None
        for page in range(1, self.MAX_PAGES + 1):
            try:
                if page == 1:
                    response = self.session.post(self.SEARCH_URL, data=form_data, timeout=30, verify=False)
                else:
                    time.sleep(0.5)
                    response = self.session.get(self.NEXT_PAGE_URL, timeout=30, verify=False)
                response.raise_for_status()
                ids, has_next, page_total = self._parse_search_results(response.text)
                new_ids = [id_ for id_ in ids if id_ not in seen]
                if page > 1 and not new_ids:
                    raise ValueError("Pagination returned no new TTB IDs")
                if reported_total is not None and page_total is not None and page_total != reported_total:
                    raise ValueError(f"Registry result total changed from {reported_total} to {page_total}")
            except (requests.RequestException, ValueError) as error:
                result.error = f"{date_from} to {date_to}, page {page}: {error}"
                break

            result.ids.extend(new_ids)
            seen.update(new_ids)
            if page_total is not None:
                reported_total = page_total
            result.pages += 1
            if self.verbose:
                print(f"  {date_from} to {date_to}, page {page}: {len(ids)} TTB IDs")
            if not has_next:
                if reported_total is not None and len(seen) != reported_total:
                    result.error = (f"{date_from} to {date_to}: collected {len(seen)} IDs "
                                    f"but the registry reported {reported_total}")
                return result
        else:
            result.error = f"{date_from} to {date_to}: reached the {self.MAX_PAGES}-page limit with more results"
        return result

    @staticmethod
    def _parse_search_results(html_content):
        soup = BeautifulSoup(html_content, "html.parser")
        ids = {}
        has_next = False
        for link in soup.find_all("a", href=True):
            url = urlsplit(link["href"])
            query = parse_qs(url.query)
            if url.path.endswith("/publicPageBasicCola.do") or url.path == "publicPageBasicCola.do":
                has_next |= query.get("pgfcn") == ["nextset"]
            if re.fullmatch(r"Next\s*>", link.get_text(strip=True), re.IGNORECASE):
                has_next = True
            if url.path.rsplit("/", 1)[-1].lower() == "viewcoladetails.do":
                for ttbid in query.get("ttbid", []):
                    if re.fullmatch(r"[0-9]+", ttbid):
                        ids[ttbid] = None

        text = " ".join(soup.stripped_strings)
        total = re.search(r"Total Matching Records:\s*([\d,]+)", text, re.IGNORECASE)
        if not ids and (has_next or "no results were found that match the search criteria specified"
                        not in text.lower()):
            raise ValueError("Unrecognized registry response: no TTB IDs or explicit no-results message")
        return list(ids), has_next, int(total[1].replace(",", "")) if total else None


def iso_date(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(f"Invalid date {value!r}; expected YYYY-MM-DD")
    return date.fromisoformat(value)


def resolve_dates(date_from, date_to, checkpoint=None):
    end = iso_date(date_to) if date_to else datetime.now(timezone.utc).date()
    start = iso_date(date_from) if date_from else end - timedelta(days=7)
    if checkpoint and not (date_from or date_to):
        start = min(start, iso_date(checkpoint))
    if start > end:
        raise ValueError("Start date must not be after the end date")
    return start, end


def search_windows(finder, start, end, origin, class_from, class_to):
    result = SearchResult()
    while start <= end:
        window_end = start + timedelta(days=min(6, (end - start).days))
        window = finder.search_ttb_registry(
            start.strftime("%m/%d/%Y"), window_end.strftime("%m/%d/%Y"),
            origin, class_from, class_to,
        )
        result.ids.extend(window.ids)
        result.pages += window.pages
        if window.error:
            result.error = window.error
            break
        if window_end == end:
            break
        start = window_end + timedelta(days=1)
    result.ids = list(dict.fromkeys(result.ids))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="date_from", help="Start date (YYYY-MM-DD; default: 7 days before end)")
    parser.add_argument("--to", dest="date_to", help="End date (YYYY-MM-DD; default: today UTC)")
    parser.add_argument("--checkpoint", help="Earlier start date for catch-up when no dates are specified")
    parser.add_argument("--origin", default="", help="TTB origin code (default: all)")
    parser.add_argument("--class-from", default="100")
    parser.add_argument("--class-to", default="150")
    parser.add_argument("--labels-dir", type=Path, default=Path("labels"))
    parser.add_argument("--legacy-batch", type=int, default=25,
                        help="Unverified legacy label folders to re-check per run (default: 25)")
    parser.add_argument("--output", type=Path, help="Write JSON results, including any partial results")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    try:
        start, end = resolve_dates(args.date_from, args.date_to, args.checkpoint)
    except (ValueError, OverflowError) as error:
        print(f"TTB search input error: {error}", file=sys.stderr)
        if args.output:
            args.output.write_text(json.dumps({"status": "invalid_dates", "error": str(error)}, indent=2) + "\n",
                                   encoding="utf-8")
        return 1

    finder = TTBLabelFinder(args.verbose)
    search = search_windows(finder, start, end, args.origin, args.class_from, args.class_to)
    backlog = pending_ids(args.labels_dir, args.legacy_batch)
    legacy_remaining = len(legacy_ids(args.labels_dir))
    candidates = [ttbid for ttbid in search.ids if needs_processing(args.labels_dir / ttbid)]
    candidates = list(dict.fromkeys(backlog + candidates))

    print(f"TTB search {search.status}: {start} to {end}, {search.pages} page(s), "
          f"{len(search.ids)} registry result(s), {len(candidates)} label(s) to process "
          f"({len(backlog)} from backlog; {legacy_remaining} unverified legacy folder(s) remain)")
    if search.error:
        print(f"TTB search incomplete: {search.error}", file=sys.stderr)
    for ttbid in candidates:
        print(f"  {ttbid}: {finder.DETAIL_URL}{ttbid}")

    if args.output:
        data = {
            "status": search.status,
            "error": search.error,
            "date_range": {"from": start.isoformat(), "to": end.isoformat()},
            "filters": {"origin_code": args.origin, "class_type_from": args.class_from, "class_type_to": args.class_to},
            "pages": search.pages,
            "new_ttb_ids": candidates,
            "count": len(candidates),
            "backlog_count": len(backlog),
            "legacy_unverified_count": legacy_remaining,
            "total_registry_results": len(search.ids),
        }
        args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return int(search.error is not None)


if __name__ == "__main__":
    sys.exit(main())
