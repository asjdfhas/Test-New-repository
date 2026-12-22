"""Seoul weather for VRChat. Data: 기상청 단기예보 조회서비스 (getVilageFcst)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

KST = timezone(timedelta(hours=9))
API = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst"
GRID = (60, 127)
ISSUES = (2, 5, 8, 11, 14, 17, 20, 23)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def issue_at(now):
    ready = now.astimezone(KST) - timedelta(minutes=15)
    midnight = ready.replace(hour=0, minute=0, second=0, microsecond=0)
    return max(midnight + timedelta(hours=h) for h in (-1, *ISSUES) if h <= ready.hour)


def interval_end(now):
    return now.astimezone(KST).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def code_for(sky, pty):
    # The world has no mixed precipitation effect. Render mixed precipitation as rain.
    if pty == "0":
        return {"1": 0, "3": 2, "4": 3}[sky]
    return {"1": 61, "2": 61, "3": 71, "4": 80}[pty]


def station_rows(items, issue):
    issued = (issue.strftime("%Y%m%d"), issue.strftime("%H%M"))
    for row in items:
        if (row.get("baseDate"), row.get("baseTime")) != issued:
            continue
        if (str(row.get("nx")), str(row.get("ny"))) == (str(GRID[0]), str(GRID[1])):
            yield row


def degrees(value):
    try:
        n = float(value)
    except (ValueError, TypeError):
        return None
    return n if -60 <= n <= 60 else None


def add_daily(days, rows):
    # Later KMA releases omit a minimum/maximum once its forecast time has passed.
    for row in rows:
        day = days.get(row.get("fcstDate"))
        name = {"TMN": "min_c", "TMX": "max_c"}.get(row.get("category"))
        temp = degrees(row.get("fcstValue"))
        if day is not None and name and temp is not None:
            day.setdefault(name, temp)


def daily_forecast(key, now, issue, rows):
    midnight = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    days = {}
    for offset in (0, 1):
        date = (midnight + timedelta(days=offset)).strftime("%Y%m%d")
        days[date] = {"date_kst": int(date)}
    add_daily(days, rows)
    today, tomorrow = days.values()
    for early in (midnight + timedelta(hours=2), midnight - timedelta(hours=1)):
        if "min_c" in today and "max_c" in today:
            break
        if early >= issue:
            continue
        try:
            add_daily(days, station_rows(fetch(key, early), early))
        except urllib.error.HTTPError as error:
            if error.code in (401, 403, 429):
                break
        except Exception:
            # A missing range must not interrupt the current sky forecast.
            continue
    for day in days.values():
        if day.get("min_c", -60) > day.get("max_c", 60):
            day.pop("min_c", None)
            day.pop("max_c", None)
    return today, tomorrow


def convert(rows, target):
    times = {(target.strftime("%Y%m%d"), target.strftime("%H%M"))}
    if target.hour == 0:
        times.add(((target - timedelta(days=1)).strftime("%Y%m%d"), "2400"))
    selected = {}
    for row in rows:
        if (row.get("fcstDate"), row.get("fcstTime")) not in times:
            continue
        if row["category"] in ("SKY", "PTY", "TMP"):
            selected[row["category"]] = str(row["fcstValue"]).strip()
    number = code_for(selected["SKY"], selected["PTY"])
    current = {"weather_code": number}
    temp = degrees(selected.get("TMP"))
    if temp is not None:
        current["temperature_c"] = temp
    return {
        "source": "KMA",
        "credit": "기상청 단기예보 조회서비스",
        "city": "Seoul",
        "forecast_kst": target.isoformat(timespec="seconds"),
        "forecast_date_kst": int(target.strftime("%Y%m%d")),
        "forecast_hour_kst": target.hour,
        "current": current,
    }


def fetch(key, issue):
    args = {"serviceKey": key, "pageNo": 1, "numOfRows": 1000, "dataType": "JSON",
            "base_date": issue.strftime("%Y%m%d"), "base_time": issue.strftime("%H%M"),
            "nx": GRID[0], "ny": GRID[1]}
    url = API + "?" + urllib.parse.urlencode(args)
    client = urllib.request.build_opener(NoRedirect())
    with client.open(url, timeout=25) as response:
        body = json.loads(response.read(2_000_000).decode("utf-8-sig"))["response"]
    if str(body["header"]["resultCode"]) != "00":
        raise ValueError("API response rejected")
    return body["body"]["items"]["item"]


def main():
    raw = os.environ.get("KMA_SERVICE_KEY", "").strip()
    if not raw:
        sys.exit("KMA_SERVICE_KEY is missing")
    key = urllib.parse.unquote(raw)
    now = datetime.now(KST)
    target = interval_end(now)
    for age in (0, 3, 6):
        issue = issue_at(now) - timedelta(hours=age)
        try:
            rows = list(station_rows(fetch(key, issue), issue))
            result = convert(rows, target)
            result["daily"], result["tomorrow"] = daily_forecast(key, now, issue, rows)
        except urllib.error.HTTPError as error:
            print("KMA HTTP status", error.code)
            if error.code in (401, 403, 429):
                break
            continue
        except Exception:
            # Never print the original request URL, exception, or response body.
            print("No usable KMA forecast for this issue")
            continue
        output = Path("public")
        output.mkdir(exist_ok=True)
        (output / "seoul.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("Forecast interval ending", result["forecast_kst"], "code", result["current"]["weather_code"])
        return
    sys.exit("No valid forecast. Keeping the last successful deployment.")


if __name__ == "__main__":
    main()
