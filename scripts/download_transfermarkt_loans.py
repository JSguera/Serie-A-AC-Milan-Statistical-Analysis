"""Download AC Milan loan-out transactions from Transfermarkt's season page."""

import argparse
import csv
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser
from pathlib import Path


BASE_URL = "https://www.transfermarkt.com"
USER_AGENT = "SerieAMilanLoansResearch/1.0"


def clean_text(parts: list[str]) -> str:
    return " ".join("".join(parts).split())


class TableRowParser(HTMLParser):
    """Collect top-level table rows while retaining nested-cell text and links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row_depth = 0
        self.row = None
        self.cell = None
        self.link = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "tr":
            if self.row_depth == 0:
                self.row = {"cells": [], "links": [], "text": []}
            self.row_depth += 1
            return
        if not self.row_depth or self.row is None:
            return
        if tag == "td" and self.row_depth == 1:
            self.cell = {"parts": [], "links": []}
            self.row["cells"].append(self.cell)
        elif tag == "a":
            self.link = {
                "href": attributes.get("href", ""),
                "title": attributes.get("title", ""),
                "parts": [],
            }
            self.row["links"].append(self.link)
            if self.cell is not None:
                self.cell["links"].append(self.link)

    def handle_data(self, data: str) -> None:
        if self.row is None:
            return
        self.row["text"].append(data)
        if self.cell is not None:
            self.cell["parts"].append(data)
        if self.link is not None:
            self.link["parts"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.link = None
            return
        if tag == "td" and self.row_depth == 1:
            self.cell = None
            return
        if tag == "tr" and self.row_depth:
            self.row_depth -= 1
            if self.row_depth == 0 and self.row is not None:
                for cell in self.row["cells"]:
                    cell["text"] = clean_text(cell.pop("parts"))
                for link in self.row["links"]:
                    link["text"] = clean_text(link.pop("parts"))
                self.row["text"] = clean_text(self.row["text"])
                self.rows.append(self.row)
                self.row = None
                self.cell = None
                self.link = None


class TransfermarktClient:
    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.last_request = 0.0

    def get(self, url: str) -> str:
        wait = self.delay - (time.monotonic() - self.last_request)
        if wait > 0:
            time.sleep(wait)
        request = Request(url, headers={"User-Agent": USER_AGENT})
        self.last_request = time.monotonic()
        try:
            with urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8", errors="replace")
        except HTTPError as error:
            raise RuntimeError(
                f"Transfermarkt returned HTTP {error.code}; stopping without retry or bypass."
            ) from error
        except (URLError, TimeoutError) as error:
            raise RuntimeError(f"Transfermarkt request failed for {url}: {error}") from error


def check_robots(client: TransfermarktClient, page_url: str) -> None:
    robots_url = f"{BASE_URL}/robots.txt"
    robots_text = client.get(robots_url)
    robots = RobotFileParser()
    robots.set_url(robots_url)
    robots.parse(robots_text.splitlines())
    if not robots.can_fetch(USER_AGENT, page_url):
        raise RuntimeError(f"robots.txt disallows this downloader from fetching {page_url}")


def parse_candidate_loans(html: str) -> list[dict[str, str]]:
    parser = TableRowParser()
    parser.feed(html)
    candidates = {}
    player_path = re.compile(r"/profil/spieler/(\d+)")
    transfer_path = re.compile(r"/jumplist/transfers/spieler/(\d+)/transfer_id/(\d+)")

    for row in parser.rows:
        if not row["cells"]:
            continue
        fee_text = row["cells"][-1]["text"]
        if not re.search(r"\bloan\b", fee_text, re.IGNORECASE):
            continue
        player_link = next(
            (link for link in row["links"] if player_path.search(link["href"])), None
        )
        transfer_link = next(
            (link for link in row["links"] if transfer_path.search(link["href"])), None
        )
        if player_link is None or transfer_link is None:
            continue
        player_match = player_path.search(player_link["href"])
        transfer_match = transfer_path.search(transfer_link["href"])
        candidates[transfer_match.group(2)] = {
            "player_name": player_link["title"] or player_link["text"],
            "transfermarkt_player_id": player_match.group(1),
            "transfer_id": transfer_match.group(2),
            "transfer_url": urljoin(BASE_URL, transfer_link["href"]),
            "listed_fee": fee_text,
        }
    return list(candidates.values())


def parse_transfer_details(html: str, season_label: str) -> dict[str, str]:
    parser = TableRowParser()
    parser.feed(html)
    transfer_date = ""
    transfer_season = ""
    clubs = []
    fee = ""
    for row in parser.rows:
        date_match = re.search(
            r"Season\s+(\d{2}/\d{2})\s*[-–]\s*(\d{2}/\d{2}/\d{4})",
            row["text"],
        )
        if date_match:
            transfer_season = date_match.group(1)
            transfer_date = datetime.strptime(date_match.group(2), "%d/%m/%Y").date().isoformat()

        row_clubs = {}
        for link in row["links"]:
            club_match = re.search(r"/transfers/verein/(\d+)(?:/|$)", link["href"])
            if club_match:
                row_clubs.setdefault(
                    club_match.group(1), link["title"] or link["text"]
                )
        if len(row_clubs) >= 2 and not clubs:
            clubs = list(row_clubs.items())

        for index, cell in enumerate(row["cells"]):
            if cell["text"].casefold() == "fee" and index > 0:
                fee = row["cells"][index - 1]["text"]

    if transfer_season != season_label:
        raise ValueError(
            f"Transfer detail season {transfer_season!r} did not match {season_label!r}"
        )
    if not transfer_date or len(clubs) < 2:
        raise ValueError("Could not extract transfer date and both clubs from detail page")
    return {
        "transfer_date": transfer_date,
        "from_club_id": clubs[0][0],
        "from_club": clubs[0][1],
        "to_club_id": clubs[1][0],
        "to_club": clubs[1][1],
        "fee": fee,
    }


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = [
        "season",
        "player_name",
        "transfermarkt_player_id",
        "from_club",
        "from_club_id",
        "to_club",
        "to_club_id",
        "transfer_date",
        "transfer_type",
        "fee",
        "transfer_url",
        "source_page_url",
        "retrieved_utc",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season-id", default="2025", help="Transfermarkt season ID")
    parser.add_argument("--season-label", default="25/26", help="Expected season label")
    parser.add_argument("--club-id", default="5", help="Transfermarkt club ID for AC Milan")
    parser.add_argument(
        "--output",
        default="data/raw/transfermarkt/2025-2026/ac-milan/loans_out.csv",
        help="Destination CSV path",
    )
    parser.add_argument(
        "--delay", type=float, default=1.5, help="Minimum seconds between requests (at least 1)"
    )
    args = parser.parse_args()
    if args.delay < 1:
        parser.error("--delay must be at least 1 second")

    source_page_url = (
        f"{BASE_URL}/ac-milan/transfers/verein/{args.club_id}/"
        f"saison_id/{args.season_id}/plus/1"
    )
    client = TransfermarktClient(args.delay)
    check_robots(client, source_page_url)
    season_html = client.get(source_page_url)
    expected_heading = f"transfers {args.season_label}".casefold()
    plain_text = clean_text([re.sub(r"<[^>]+>", " ", season_html)])
    if expected_heading not in plain_text.casefold():
        raise RuntimeError(f"Source page did not confirm season {args.season_label}")

    candidates = parse_candidate_loans(season_html)
    if not candidates:
        raise RuntimeError("No loan transaction links found; page structure may have changed")

    loans = []
    retrieved_utc = datetime.now(timezone.utc).isoformat()
    for candidate in candidates:
        details = parse_transfer_details(
            client.get(candidate["transfer_url"]), args.season_label
        )
        if details["from_club_id"] != args.club_id or details["to_club_id"] == args.club_id:
            continue
        loans.append(
            {
                "season": args.season_label,
                "player_name": candidate["player_name"],
                "transfermarkt_player_id": candidate["transfermarkt_player_id"],
                "from_club": details["from_club"],
                "from_club_id": details["from_club_id"],
                "to_club": details["to_club"],
                "to_club_id": details["to_club_id"],
                "transfer_date": details["transfer_date"],
                "transfer_type": "loan out",
                "fee": details["fee"] or candidate["listed_fee"],
                "transfer_url": candidate["transfer_url"],
                "source_page_url": source_page_url,
                "retrieved_utc": retrieved_utc,
            }
        )

    if not loans:
        raise RuntimeError("No Milan loan-out transactions found for the selected season")
    transfer_ids = [
        re.search(r"transfer_id/(\d+)", loan["transfer_url"]).group(1)
        for loan in loans
    ]
    if len(transfer_ids) != len(set(transfer_ids)):
        raise ValueError("Duplicate Transfermarkt transfer IDs found")

    output_path = Path(args.output)
    write_csv(output_path, loans)
    print(f"Saved {len(loans)} Milan loan-out transactions to {output_path}")
    for loan in loans:
        print(
            f"{loan['transfer_date']}: {loan['player_name']} -> {loan['to_club']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())