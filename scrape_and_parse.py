import re
from html.parser import HTMLParser
import json
import os
import cloudscraper
from bs4 import BeautifulSoup

class IDXTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_table = False
        self.in_tbody = False
        self.in_tr = False
        self.in_td = False
        self.current_row = []
        self.current_cell = []
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.in_table = True
        elif tag == 'tbody' and self.in_table:
            self.in_tbody = True
        elif tag == 'tr' and self.in_tbody:
            self.in_tr = True
            self.current_row = []
        elif tag == 'td' and self.in_tr:
            self.in_td = True
            self.current_cell = []

    def handle_endtag(self, tag):
        if tag == 'td' and self.in_td:
            self.in_td = False
            text = " ".join(self.current_cell)
            text = re.sub(r'\s+', ' ', text).strip()
            self.current_row.append(text)
        elif tag == 'tr' and self.in_tr:
            self.in_tr = False
            if self.current_row:
                self.rows.append(self.current_row)
        elif tag == 'tbody' and self.in_tbody:
            self.in_tbody = False
        elif tag == 'table' and self.in_table:
            self.in_table = False

    def handle_data(self, data):
        if self.in_td:
            self.current_cell.append(data)

def parse_percentage(val_str):
    if not val_str or val_str in ['-', 'N/A', '']:
        return None
    val_str = val_str.replace('%', '').strip()
    try:
        return float(val_str) / 100.0
    except ValueError:
        return None

def parse_price(val_str):
    if not val_str:
        return 0
    # Remove thousand separators
    val_str = val_str.replace('.', '').strip()
    try:
        return int(val_str)
    except ValueError:
        return 0

def check_ara(price, d1_change):
    if d1_change is None or price <= 0:
        return False
    pct = d1_change * 100.0
    if price < 200:
        return pct >= 34.0
    elif price <= 5000:
        return pct >= 24.0
    else:
        return pct >= 19.0

def scrape_and_process():
    print("Fetching company profiles for sector mapping...")
    sector_mapping = {}
    try:
        scraper = cloudscraper.create_scraper()
        profile_url = "https://www.idx.co.id/primary/ListedCompany/GetCompanyProfiles?start=0&length=2000"
        response = scraper.get(profile_url, timeout=15)
        if response.status_code == 200:
            profiles = response.json().get("data", [])
            for item in profiles:
                t = item.get("KodeEmiten")
                s = item.get("Sektor")
                if t and s:
                    sector_mapping[t.strip().upper()] = s.strip()
            print(f"Successfully mapped {len(sector_mapping)} company sectors.")
    except Exception as e:
        print(f"Failed to fetch sectors: {e}")

    url = "https://www.idx.co.id/id/perusahaan-tercatat/kinerja-saham-tercatat-baru"
    
    print("Fetching data from IDX...")
    html = None
    try:
        scraper = cloudscraper.create_scraper()
        response = scraper.get(url, timeout=15)
        if response.status_code == 200:
            html = response.text
        else:
            print(f"Error fetching URL: Status {response.status_code}")
    except Exception as e:
        print(f"Error fetching URL: {e}")

    if not html:
        print("Fallback: Loading existing public/data.json to update E-IPO...")
        try:
            with open("public/data.json", "r") as f:
                existing_data = json.load(f)
            
            existing_active = existing_data.get("active_ipos", [])
            active_ipos = fetch_active_ipos()
            if not active_ipos:
                print("E-IPO fetch returned empty/failed. Retaining existing active E-IPOs.")
                active_ipos = existing_active
                
            # Scrape IHSG data in fallback
            ihsg_data = fetch_ihsg_data()
            if not ihsg_data:
                print("IHSG fetch returned empty/failed. Retaining existing IHSG data.")
                ihsg_data = existing_data.get("ihsg", None)

            existing_data["active_ipos"] = active_ipos
            existing_data["ihsg"] = ihsg_data
            existing_data["last_updated"] = os.popen("date -u +'%Y-%m-%dT%H:%M:%SZ'").read().strip()
            
            os.makedirs("public", exist_ok=True)
            with open("public/data.json", "w") as f:
                json.dump(existing_data, f, indent=2)
            print("Successfully updated active E-IPOs and IHSG in existing public/data.json.")
            return True
        except Exception as ex:
            print(f"Fallback failed: {ex}")
            return False

    table_match = re.search(r'<table.*?>.*?</table>', html, re.DOTALL | re.IGNORECASE)
    if not table_match:
        print("Table not found in the HTML content.")
        return False

    table_html = table_match.group(0)
    parser = IDXTableParser()
    parser.feed(table_html)

    # The first row is headers, second row is subheaders for Price Movements (1D, 1W, 1M, 6M, 1Y)
    raw_rows = parser.rows
    if len(raw_rows) < 3:
        print("Insufficient rows parsed.")
        return False

    ipo_list = []
    underwriters_map = {}

    for row in raw_rows[2:]:
        if len(row) < 12:
            continue
        
        # Row layout:
        # ['No', 'Kode', 'Nama', 'Tanggal Pencatatan', 'IPO Raised Fund*', 'Harga IPO**', '1D', '1W', '1M', '6M', '1Y', 'Underwriter']
        no = row[0]
        ticker = row[1]
        name = row[2]
        date = row[3]
        raised_fund = row[4]
        price = parse_price(row[5])
        
        d1 = parse_percentage(row[6])
        w1 = parse_percentage(row[7])
        m1 = parse_percentage(row[8])
        m6 = parse_percentage(row[9])
        y1 = parse_percentage(row[10])
        
        raw_uw = row[11]
        # Split underwriters by semicolon
        uw_list = [u.strip() for u in raw_uw.split(';') if u.strip()]
        
        is_d1_ara = check_ara(price, d1)
        
        ipo_item = {
            "no": no,
            "ticker": ticker,
            "name": name,
            "date": date,
            "price": price,
            "raised_fund": raised_fund,
            "sector": sector_mapping.get(ticker, "Financials"),
            "d1": d1,
            "w1": w1,
            "m1": m1,
            "m6": m6,
            "y1": y1,
            "underwriters": uw_list,
            "is_ara": is_d1_ara
        }
        ipo_list.append(ipo_item)

        # Process underwriter stats
        for uw in uw_list:
            if uw not in underwriters_map:
                underwriters_map[uw] = {
                    "name": uw,
                    "total_ipos": 0,
                    "ara_count": 0,
                    "returns_1d": [],
                    "returns_1w": [],
                    "returns_1m": [],
                    "returns_6m": [],
                    "returns_1y": [],
                    "stocks": []
                }
            
            stats = underwriters_map[uw]
            stats["total_ipos"] += 1
            if is_d1_ara:
                stats["ara_count"] += 1
            
            if d1 is not None: stats["returns_1d"].append(d1)
            if w1 is not None: stats["returns_1w"].append(w1)
            if m1 is not None: stats["returns_1m"].append(m1)
            if m6 is not None: stats["returns_6m"].append(m6)
            if y1 is not None: stats["returns_1y"].append(y1)
            
            stats["stocks"].append({
                "ticker": ticker,
                "name": name,
                "date": date,
                "price": price,
                "d1": d1,
                "is_ara": is_d1_ara
            })

    # Compile final underwriter list with averages
    underwriter_list = []
    for uw, stats in underwriters_map.items():
        def avg(lst):
            return sum(lst) / len(lst) if lst else None

        underwriter_list.append({
            "name": stats["name"],
            "total_ipos": stats["total_ipos"],
            "ara_count": stats["ara_count"],
            "ara_rate": stats["ara_count"] / stats["total_ipos"] if stats["total_ipos"] > 0 else 0,
            "avg_1d": avg(stats["returns_1d"]),
            "avg_1w": avg(stats["returns_1w"]),
            "avg_1m": avg(stats["returns_1m"]),
            "avg_6m": avg(stats["returns_6m"]),
            "avg_1y": avg(stats["returns_1y"]),
            "stocks": stats["stocks"]
        })

    # Sort underwriters by total ipos desc, then ara rate desc
    underwriter_list.sort(key=lambda x: (x["total_ipos"], x["ara_rate"]), reverse=True)

    # Load existing active IPOs as fallback in case E-IPO fetch fails
    existing_active = []
    try:
        with open("public/data.json", "r") as f:
            existing_active = json.load(f).get("active_ipos", [])
    except:
        pass

    # Scrape active E-IPOs
    active_ipos = fetch_active_ipos()
    if not active_ipos:
        print("E-IPO fetch returned empty/failed. Retaining existing active E-IPOs.")
        active_ipos = existing_active

    # Scrape IHSG data
    ihsg_data = fetch_ihsg_data()
    if not ihsg_data:
        print("IHSG fetch returned empty/failed. Retaining existing IHSG data.")
        try:
            with open("public/data.json", "r") as f:
                ihsg_data = json.load(f).get("ihsg", None)
        except Exception as ex:
            print(f"Failed to load existing IHSG data: {ex}")
            ihsg_data = None

    output_data = {
        "last_updated": os.popen("date -u +'%Y-%m-%dT%H:%M:%SZ'").read().strip(),
        "total_ipos": len(ipo_list),
        "ipos": ipo_list,
        "active_ipos": active_ipos,
        "underwriters": underwriter_list,
        "ihsg": ihsg_data
    }

    # Ensure public folder exists
    os.makedirs("public", exist_ok=True)
    with open("public/data.json", "w") as f:
        json.dump(output_data, f, indent=2)

    print(f"Successfully processed {len(ipo_list)} IPOs and {len(underwriter_list)} Underwriters.")
    print("Saved results to public/data.json")
    return True

def fetch_active_ipos():
    print("Fetching active E-IPOs from e-IPO...")
    try:
        scraper = cloudscraper.create_scraper()
        response = scraper.get("https://e-ipo.co.id/id/ipo/index", timeout=15)
        if response.status_code != 200:
            print(f"E-IPO fetch failed with status: {response.status_code}")
            return []
            
        soup = BeautifulSoup(response.text, 'html.parser')
        cards = soup.select(".pricing-box")
        active_list = []
        
        for card in cards:
            status_el = card.select_one(".pricing-title h3")
            status = status_el.text.strip() if status_el else "Unknown"
            
            name_el = card.select_one("h5.nobottommargin")
            if not name_el:
                continue
            name_text = name_el.text.strip()
            
            # Extract Ticker and Company Name
            ticker_match = re.search(r'\(([^)]+)\)', name_text)
            ticker = ticker_match.group(1).strip() if ticker_match else "TBA"
            company_name = re.sub(r'\([^)]+\)', '', name_text).strip()
            
            # Parse detail fields
            sector = "Other"
            price_range = "-"
            date = "-"
            shares = "-"
            prospectus = ""
            additional_info = ""
            
            list_items = card.select("div.pricing-features ul li")
            for item in list_items:
                title_el = item.select_one("h5")
                val_el = item.select_one("p")
                if not title_el or not val_el:
                    continue
                title = title_el.text.strip().lower()
                val = val_el.text.strip()
                
                if "sektor" in title:
                    sector = val
                elif "harga" in title:
                    price_range = val
                elif "tanggal" in title:
                    date = val
                elif "saham" in title:
                    shares = val
                elif "prospektus" in title:
                    a_tag = val_el.select_one("a")
                    if a_tag and a_tag.has_attr('href'):
                        prospectus = "https://e-ipo.co.id" + a_tag['href']
                elif "informasi" in title:
                    a_tag = val_el.select_one("a")
                    if a_tag and a_tag.has_attr('href'):
                        additional_info = "https://e-ipo.co.id" + a_tag['href']
            
            # Get detailed schedule and share details from the E-IPO detail page
            underwriters = []
            bb_dates = "-"
            bb_price = "-"
            offering_dates = "-"
            offering_price = "-"
            allotment_date = "-"
            distribution_date = "-"
            listing_date = "-"
            shares_offered = "-"

            link_el = card.select_one("div.pricing-action a")
            if link_el and link_el.has_attr('href'):
                detail_url = "https://e-ipo.co.id" + link_el['href']
                try:
                    det_res = scraper.get(detail_url, timeout=8)
                    if det_res.status_code == 200:
                        det_soup = BeautifulSoup(det_res.text, 'html.parser')
                        
                        # Extract shares offered
                        shares_label = det_soup.find(text=re.compile("Jumlah Saham Ditawarkan", re.I))
                        if shares_label:
                            shares_p = shares_label.find_parent().find_next_sibling("p") if hasattr(shares_label, 'find_parent') else None
                            if shares_p:
                                shares_offered = shares_p.text.strip()
                            else:
                                shares_parent = shares_label.parent if hasattr(shares_label, 'parent') else None
                                if shares_parent and shares_parent.find_next("p"):
                                    shares_offered = shares_parent.find_next("p").text.strip()
                        
                        # Locate schedule dates
                        # Book Building
                        bb_header = det_soup.find("h5", string=re.compile("Book Building", re.I))
                        if bb_header:
                            p_tags = bb_header.parent.select("p.nobottommargin")
                            if len(p_tags) >= 2:
                                bb_dates = p_tags[0].text.strip()
                                bb_price = p_tags[1].text.strip()
                            elif len(p_tags) == 1:
                                bb_dates = p_tags[0].text.strip()
                                
                        # Penawaran Umum
                        pu_header = det_soup.find("h5", string=re.compile("Penawaran Umum", re.I))
                        if pu_header:
                            p_tags = pu_header.parent.select("p.nobottommargin")
                            if len(p_tags) >= 2:
                                offering_dates = p_tags[0].text.strip()
                                offering_price = p_tags[1].text.strip()
                            elif len(p_tags) == 1:
                                offering_dates = p_tags[0].text.strip()
                                
                        # Penjatahan
                        allot_header = det_soup.find("h5", string=re.compile("Penjatahan", re.I))
                        if allot_header:
                            allot_p = allot_header.parent.find("p", class_="nobottommargin")
                            if allot_p:
                                allotment_date = allot_p.text.strip()
                            
                        # Distribusi
                        dist_header = det_soup.find("h5", string=re.compile("Distribusi", re.I))
                        if dist_header:
                            dist_p = dist_header.parent.find("p", class_="nobottommargin")
                            if dist_p:
                                distribution_date = dist_p.text.strip()
                            
                        # Tanggal Pencatatan
                        list_header = det_soup.find("h5", string=re.compile("Tanggal Pencatatan", re.I))
                        if list_header:
                            list_p = list_header.parent.find("p", class_="nobottommargin")
                            if list_p:
                                listing_date = list_p.text.strip()

                        # Locate broker names or underwriter info in tables
                        for tr in det_soup.select("tr"):
                            tr_text = tr.text.lower()
                            if "penjamin" in tr_text:
                                td_el = tr.select("td")
                                if len(td_el) >= 2:
                                    uw_text = td_el[1].text.strip()
                                    # Clean up underwriter names (split and remove prefix e.g. "LG - ")
                                    raw_underwriters = [u.strip() for u in re.split(r'[;\n,]', uw_text) if u.strip()]
                                    underwriters = [re.sub(r'^[A-Z]{2}\s*-\s*', '', u).strip() for u in raw_underwriters]
                                    break
                except Exception as ex:
                    print(f"Error fetching E-IPO details: {ex}")
            
            active_list.append({
                "ticker": ticker,
                "name": company_name,
                "date": date,
                "priceRange": price_range,
                "raisedFund": "-",
                "d1": None,
                "w1": None,
                "m1": None,
                "underwriters": underwriters or ["TBA"],
                "status": status,
                "sector": sector,
                "isAra": False,
                "prospectus": prospectus,
                "additionalInfo": additional_info,
                # Schedule fields
                "bbDates": bb_dates,
                "bbPrice": bb_price,
                "offeringDates": offering_dates,
                "offeringPrice": offering_price,
                "allotmentDate": allotment_date,
                "distributionDate": distribution_date,
                "listingDate": listing_date,
                "sharesOffered": shares_offered
            })
            
        print(f"Successfully scraped {len(active_list)} active E-IPOs.")
        return active_list
    except Exception as e:
        print(f"Error scraping E-IPOs: {e}")
        return []

def fetch_ihsg_data():
    print("Fetching IHSG (Jakarta Composite Index) data from Yahoo Finance...")
    try:
        scraper = cloudscraper.create_scraper()
        # Querying 30 days of daily data for ^JKSE (IHSG)
        url = "https://query1.finance.yahoo.com/v8/finance/chart/%5EJKSE?interval=1d&range=30d"
        response = scraper.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}, timeout=15)
        if response.status_code == 200:
            res_json = response.json()
            chart = res_json.get("chart", {}).get("result", [])[0]
            indicators = chart.get("indicators", {}).get("quote", [])[0]
            close_prices = indicators.get("close", [])
            timestamps = chart.get("timestamp", [])
            
            history = []
            if timestamps and close_prices:
                for t, p in zip(timestamps, close_prices):
                    if p is not None:
                        import datetime
                        date_str = datetime.datetime.fromtimestamp(t).strftime('%Y-%m-%d')
                        history.append({"date": date_str, "value": round(p, 2)})
            
            if not history:
                return None
                
            # Latest value
            latest_val = history[-1]["value"]
            
            # Daily change calculation
            prev_val = history[-2]["value"] if len(history) > 1 else latest_val
            change_points = round(latest_val - prev_val, 2)
            change_percent = round((change_points / prev_val) * 100, 2) if prev_val else 0.0
            
            # Check meta for real-time market price updates if available
            meta = chart.get("meta", {})
            current_price = meta.get("regularMarketPrice")
            previous_close = meta.get("previousClose")
            if current_price is not None and previous_close is not None:
                latest_val = round(current_price, 2)
                change_points = round(current_price - previous_close, 2)
                change_percent = round((change_points / previous_close) * 100, 2)
                
            return {
                "latest_value": latest_val,
                "change_points": change_points,
                "change_percent": change_percent,
                "history": history
            }
        else:
            print(f"Failed to fetch IHSG: status code {response.status_code}")
            return None
    except Exception as e:
        print(f"Error fetching IHSG data: {e}")
        return None

if __name__ == "__main__":
    scrape_and_process()
