import urllib.request
import re
from html.parser import HTMLParser
import json
import os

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
    url = "https://www.idx.co.id/id/perusahaan-tercatat/kinerja-saham-tercatat-baru"
    req = urllib.request.Request(
        url, 
        headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'}
    )
    
    print("Fetching data from IDX...")
    try:
        with urllib.request.urlopen(req) as response:
            html = response.read().decode('utf-8')
    except Exception as e:
        print(f"Error fetching URL: {e}")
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

    output_data = {
        "last_updated": os.popen("date -u +'%Y-%m-%dT%H:%M:%SZ'").read().strip(),
        "total_ipos": len(ipo_list),
        "ipos": ipo_list,
        "underwriters": underwriter_list
    }

    # Ensure public folder exists
    os.makedirs("public", exist_ok=True)
    with open("public/data.json", "w") as f:
        json.dump(output_data, f, indent=2)

    print(f"Successfully processed {len(ipo_list)} IPOs and {len(underwriter_list)} Underwriters.")
    print("Saved results to public/data.json")
    return True

if __name__ == "__main__":
    scrape_and_process()
