"""Build fares.json and data downloads from airline-carrier-pairs results (read only).

Usage: python scripts/build_data.py [path to airline-carrier-pairs/results]
Reads both carrier tables:
  top100_pairs_by_marketing_carrier_<period>.parquet                    all journeys -> passengers, shares, % with stops
  top100_pairs_by_marketing_carrier_<period>_v2_fare_filtered.parquet   fare-filtered -> avg fare, avg tax, record counts
Writes fares.json (page data) and data/airline_fares_shares_<period>.xlsx + .csv.
markets.json (shapes, airports, journey totals) is copied from airline-connections-map and not rebuilt here.
"""
import html, json, pathlib, re, sys
import numpy as np
import pandas as pd
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / 'airline-carrier-pairs' / 'results'
MIN_RECORDS = 100          # fewer filtered sample records -> no average fare shown
NAMES = {'--': 'Not reported', '99': 'Multiple airlines'}
NO_LEAD = {'--', '99', 'OT'}   # never the "top airline"

D = json.loads((ROOT / 'markets.json').read_text(encoding='utf-8'))
M, TAG = D['markets'], D['period']
idx = {m['k']: i for i, m in enumerate(M)}
half_up = lambda x: np.floor(np.asarray(x, float) + 0.5).astype(int)

a = pd.read_parquet(RES / f'top100_pairs_by_marketing_carrier_{TAG}.parquet')
b = pd.read_parquet(RES / f'top100_pairs_by_marketing_carrier_{TAG}_v2_fare_filtered.parquet')
k = ['market1_key', 'market2_key', 'mkt_carrier']
df = a[k + ['carrier_name', 'est_passengers', 'est_connecting']].merge(
    b[k + ['est_passengers', 'sample_records', 'fare_x_est_pax', 'tax_x_est_pax']].rename(columns={'est_passengers': 'fare_pax'}),
    on=k, how='left', validate='1:1')
assert len(df) == len(a) == len(b)
df['carrier_name'] = df.apply(lambda r: NAMES.get(r.mkt_carrier, r.carrier_name), axis=1)

# carriers: named airlines (or a real name) kept; codes BTS gives no name for (9K, XE, ...) fold into "Other airlines"
tot = df.groupby('mkt_carrier').est_passengers.sum()
keep = [c for c in tot.sort_values(ascending=False).index
        if c in NAMES or df.loc[df.mkt_carrier == c, 'carrier_name'].iat[0] != c and tot[c] >= 1e5]
df.loc[~df.mkt_carrier.isin(keep), ['mkt_carrier', 'carrier_name']] = ['OT', 'Other airlines']
g = df.groupby(['market1_key', 'market2_key', 'mkt_carrier', 'carrier_name'], as_index=False).sum(numeric_only=True)
order = [c for c in keep if c not in NAMES] + [c for c in keep if c in NAMES] + ['OT']
cid = {c: n for n, c in enumerate(order)}
cname = g.drop_duplicates('mkt_carrier').set_index('mkt_carrier').carrier_name

g['i'] = g.market1_key.map(idx); g['j'] = g.market2_key.map(idx)
assert g[['i', 'j']].notna().all().all()
pair_tot = g.groupby(['i', 'j']).est_passengers.transform('sum')
g['share'] = g.est_passengers / pair_tot
g['conn'] = g.est_connecting / g.est_passengers
ok = g.sample_records >= MIN_RECORDS
g['fare'] = np.where(ok, g.fare_x_est_pax / g.fare_pax, np.nan)
g['tax'] = np.where(ok, g.tax_x_est_pax / g.fare_pax, np.nan)

# pair level: passengers from all journeys (= markets.json), fare over every filtered record in the pair
p = g.groupby(['i', 'j']).agg(pax=('est_passengers', 'sum'), fx=('fare_x_est_pax', 'sum'), tx=('tax_x_est_pax', 'sum'),
                              fp=('fare_pax', 'sum'), recs=('sample_records', 'sum')).reset_index()
p['fare'] = np.where(p.recs >= MIN_RECORDS, p.fx / p.fp, np.nan)
p['tax'] = np.where(p.recs >= MIN_RECORDS, p.tx / p.fp, np.nan)
lead = g[~g.mkt_carrier.isin(NO_LEAD)].sort_values(['share', 'mkt_carrier'], ascending=[False, True]).drop_duplicates(['i', 'j'])
p = p.merge(lead[['i', 'j', 'mkt_carrier', 'share']].rename(columns={'mkt_carrier': 'lead', 'share': 'lead_share'}), on=['i', 'j'], how='left')

jt = {(i, j): t for i, j, t, c in D['pairs']}
mism = sum(abs(int(half_up(r.pax)) - jt[(r.i, r.j)]) > 0 for r in p.itertuples())
assert mism == 0, f'{mism} pairs differ from markets.json'

num = lambda x, d=0: None if pd.isna(x) else (int(round(x)) if d == 0 else round(float(x), d))
gi = {key: grp.sort_values('est_passengers', ascending=False) for key, grp in g.groupby(['i', 'j'])}
out_pairs = []
for i, j, t, c in D['pairs']:
    r = p[(p.i == i) & (p.j == j)].iloc[0]
    rows = [[cid[x.mkt_carrier], int(half_up(x.est_passengers)), num(x.conn, 3), num(x.fare), num(x.tax), int(x.sample_records)]
            for x in gi[(i, j)].itertuples()]
    out_pairs.append([i, j, num(r.fare), num(r.tax), int(r.recs), rows])
# market level (circles when nothing is selected): average fare over all its pairs with the other 99
both = pd.concat([p.rename(columns={'i': 'm'}), p.rename(columns={'j': 'm'})])
mk = both.groupby('m')[['fx', 'tx', 'fp', 'recs']].sum()
# and each airline's average fare across a market's pairs with the other 99 (for the market's share bar)
gb = pd.concat([g.rename(columns={'i': 'm'}), g.rename(columns={'j': 'm'})]).groupby(['m', 'mkt_carrier'])[
    ['fare_x_est_pax', 'tax_x_est_pax', 'fare_pax', 'sample_records']].sum().reset_index()
gb = gb[gb.sample_records >= MIN_RECORDS]
mcf = {n: [[cid[r.mkt_carrier], num(r.fare_x_est_pax / r.fare_pax), num(r.tax_x_est_pax / r.fare_pax)]
           for r in grp.itertuples()] for n, grp in gb.groupby('m')}
out_markets = [[num(mk.fx[n] / mk.fp[n]), num(mk.tx[n] / mk.fp[n]), int(mk.recs[n]), mcf.get(n, [])] for n in range(len(M))]
fares = {'period': TAG, 'min_records': MIN_RECORDS, 'carriers': [[c, cname[c]] for c in order],
         'markets': out_markets, 'pairs': out_pairs}
(ROOT / 'fares.json').write_text(json.dumps(fares, separators=(',', ':')), encoding='utf-8')

# ---------- downloads
names = [m['name'] for m in M]
pairs_x = pd.DataFrame({
    'City market 1': p.i.map(lambda v: names[v]), 'City market 2': p.j.map(lambda v: names[v]),
    'Journeys, both ways': half_up(p.pax),
    'Average fare ($, excl. tax)': p.fare.round(0).astype('Int64'), 'Average tax ($)': p.tax.round(0).astype('Int64'),
    'Fare sample records': p.recs.astype(int),
    'Top airline': p.lead.map(cname), "Top airline's share (%)": (p.lead_share * 100).round(1),
}).sort_values(['Journeys, both ways', 'City market 1'], ascending=[False, True])
air_x = g.assign(pt=pair_tot).sort_values(['pt', 'i', 'j', 'est_passengers'], ascending=[False, True, True, False])
air_x = pd.DataFrame({
    'City market 1': air_x.i.map(lambda v: names[v]), 'City market 2': air_x.j.map(lambda v: names[v]),
    'Airline code': air_x.mkt_carrier.replace({'OT': ''}), 'Airline': air_x.carrier_name,
    'Journeys, both ways': half_up(air_x.est_passengers), 'Share of pair (%)': (air_x.share * 100).round(1),
    '% with stops': (air_x.conn * 100).round(1),
    'Average fare ($, excl. tax)': air_x.fare.round(0).astype('Int64'), 'Average tax ($)': air_x.tax.round(0).astype('Int64'),
    'Fare sample records': air_x.sample_records.astype(int),
})

page = (ROOT / 'index.html').read_text(encoding='utf-8')
body = re.search(r'<dialog id="about">.*?<div class="content">(.*?)</div>\s*</dialog>', page, re.S).group(1)
lines = []
for tag, txt in re.findall(r'<(p|li|h3)>(.*?)</\1>', body, re.S):
    text = html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', txt))).strip()
    lines.append('• ' + text if tag == 'li' else text)
y0, m0 = TAG.split('_to_')[0].split('-'); y1, m1 = TAG.split('_to_')[1].split('-')
lines = [f'Airline market share and average fares between the 100 busiest U.S. city markets, {m0}/{y0}–{m1}/{y1}', '',
         'Tabs: Pairs (one row per pair with sampled journeys), Airlines by pair (one row per pair and marketing airline), Methodology.',
         f'Journeys and shares use all journeys and match the top 100 city-pairs table and connections map. Fares and taxes use '
         f'fare-filtered records only and are blank when fewer than {MIN_RECORDS} records remain.', ''] + lines

(ROOT / 'data').mkdir(exist_ok=True)
xlsx = ROOT / 'data' / f'airline_fares_shares_{TAG}.xlsx'
csv = ROOT / 'data' / f'airline_fares_shares_{TAG}.csv'
air_x.to_csv(csv, index=False, encoding='utf-8-sig')
with pd.ExcelWriter(xlsx, engine='openpyxl') as w:
    pairs_x.to_excel(w, sheet_name='Pairs', index=False)
    air_x.to_excel(w, sheet_name='Airlines by pair', index=False)
    pd.DataFrame({'Methodology': lines}).to_excel(w, sheet_name='Methodology', index=False)
    for name, ws in w.sheets.items():
        ws.freeze_panes = 'A2'
        for cell in ws[1]:
            cell.font = Font(bold=True); cell.alignment = Alignment(wrap_text=True, vertical='bottom')
        for col in ws.iter_cols(min_row=2):
            for cell in col:
                if isinstance(cell.value, int) and not isinstance(cell.value, bool):
                    cell.number_format = '#,##0'
    for name, widths in {'Pairs': [26, 26, 14, 12, 10, 12, 18, 12], 'Airlines by pair': [26, 26, 8, 24, 14, 10, 10, 12, 10, 12],
                         'Methodology': [140]}.items():
        for n, wd in enumerate(widths):
            w.sheets[name].column_dimensions[get_column_letter(n + 1)].width = wd
    for row in w.sheets['Methodology'].iter_rows(min_row=2):
        row[0].alignment = Alignment(wrap_text=True, vertical='top')

print(f"fares.json {round((ROOT / 'fares.json').stat().st_size / 1e3)} KB; {len(out_pairs)} pairs, {len(order)} carriers "
      f"({', '.join(order)}); pairs with fare {int(p.fare.notna().sum())}; carrier rows {len(g)}, with fare {int(ok.sum())}")
print('top airline counts:', p.lead.value_counts().to_dict())
print(xlsx.name, round(xlsx.stat().st_size / 1e3), 'KB;', csv.name, round(csv.stat().st_size / 1e3), 'KB')
