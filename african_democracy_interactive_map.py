"""
Interactive Map of Electoral Democracy in Africa
------------------------------------------------
This script loads democracy index data for African countries from a MySQL database, 
processes and harmonizes country geometries, and generates an interactive Plotly 
choropleth map with a year slider and custom hover/click features. 
The output is an HTML file with a dynamic map for data exploration.

The "# %%" lines split the script into cells. In VS Code (with the Python and
Jupyter extensions) each cell can be run on its own with "Run Cell"; run as a
normal script, they are ignored like any other comment.
"""
# %% Imports
from sqlalchemy import create_engine, text
from getpass import getpass
import os
import urllib.request
import pandas as pd
import geopandas as gpd
import numpy as np
from shapely.ops import unary_union
from shapely.geometry import mapping
import plotly.graph_objects as go
from pathlib import Path
import webbrowser
import plotly.express as px
from shapely.geometry.polygon import orient

# %% Database connection
user = os.environ.get("MYSQL_USER") or input("MySQL user: ")
# Reads the password from the MYSQL_PASSWORD environment variable if it is set;
# otherwise asks for it. (In VS Code the prompt appears in a box at the top of the window.)
password = os.environ.get("MYSQL_PASSWORD") or getpass("MySQL password: ")
database = os.environ.get("MYSQL_DATABASE") or input("MySQL database: ")
engine = create_engine(f"mysql+pymysql://{user}:{password}@localhost/{database}")

# Test connection (prints status)
try:
    with engine.connect() as conn:
        result = conn.execute(text("SELECT '✅ Connection successful' AS status"))
        print(result.scalar())
except Exception as e:
    print(f"❌ Connection failed: {e}")

# %% Load democracy data
query = "SELECT * FROM africa_dem"
df = pd.read_sql(query, engine)
# Ensure year is integer type
df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")

# %% Load geometries (Natural Earth)
# The Natural Earth files are large, so they are downloaded once and kept in a
# cache folder in your home directory (outside the repo); later runs reuse them.
NE_CACHE = Path.home() / ".cache" / "naturalearth"

def read_naturalearth(url):
    NE_CACHE.mkdir(parents=True, exist_ok=True)
    local = NE_CACHE / url.rsplit("/", 1)[-1]
    if not local.exists():
        print(f"Downloading {local.name} (first run only)...")
        urllib.request.urlretrieve(url, local)
    return gpd.read_file(local)

# --- Load world country geometries ---
world = read_naturalearth(
    "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_countries.zip"
)
# Filter for African countries
africa = world[world['CONTINENT'] == 'Africa']

# --- Load admin-1 (province) geometries for special cases ---
admin1 = read_naturalearth(
    "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_1_states_provinces.zip"
)

# %% Prepare country geometries
# --- Special handling for Tanzania and Zanzibar ---
# Extract Zanzibar provinces and merge into single geometry
z_codes = ["TZ-07", "TZ-11", "TZ-15", "TZ-10", "TZ-06"]
z_parts = admin1[admin1["iso_3166_2"].isin(z_codes)].copy()
zanzibar_geom = unary_union(z_parts.geometry)
tanzania_geom = africa.loc[africa["NAME"] == "Tanzania", "geometry"].iloc[0]
tanzania_mainland_geom = tanzania_geom.difference(zanzibar_geom)
# Build Africa split with Tanzania (Mainland) and Zanzibar as separate features
africa_split = africa[africa["NAME"] != "Tanzania"].copy()
africa_split = pd.concat(
    [
        africa_split,
        gpd.GeoDataFrame({"NAME": ["Tanzania (Mainland)"]}, geometry=[tanzania_mainland_geom], crs=africa.crs),
        gpd.GeoDataFrame({"NAME": ["Zanzibar"]}, geometry=[zanzibar_geom], crs=africa.crs),
    ],
    ignore_index=True
)
# Clean Zanzibar geometry (remove internal boundaries)
zanzibar = gpd.GeoDataFrame({"NAME": ["Zanzibar"]}, geometry=[zanzibar_geom], crs=africa.crs)
zanzibar["geometry"] = zanzibar["geometry"].buffer(0)

# --- Add Mauritius and Seychelles if missing from Africa_split ---
islands = world[world["NAME"].isin(["Mauritius", "Seychelles"])][["NAME", "geometry"]].copy()
africa_split = pd.concat([africa_split, islands], ignore_index=True)

# --- Harmonize country names between data and geometries ---
name_mapping = {
    "Cape Verde": "Cabo Verde",
    "Central African Republic": "Central African Rep.",
    "Democratic Republic of the Congo": "Dem. Rep. Congo",
    "Equatorial Guinea": "Eq. Guinea",
    "Eswatini": "eSwatini",
    "Ivory Coast": "Côte d'Ivoire",
    "Republic of the Congo": "Congo",
    "Sao Tome and Principe": "São Tomé and Principe",
    "South Sudan": "S. Sudan",
    "The Gambia": "Gambia",
    "Tanzania": "Tanzania (Mainland)",
    "Zanzibar": "Zanzibar",
}
df["country_name_vdem"] = df["country_name"]
df["country_name_ne"] = df["country_name_vdem"].replace(name_mapping)
df_only = sorted(set(df["country_name_ne"]) - set(africa_split["NAME"]))
africa_only = sorted(set(africa_split["NAME"]) - set(df["country_name_ne"]))

# --- Prepare data for selected year ---
year = 2025  # Change this to select a different year
df_merge = df.copy()
df_merge["year"] = pd.to_numeric(df_merge["year"], errors="coerce").astype("Int64")
df_merge["elect_dem_ind"] = pd.to_numeric(df_merge["elect_dem_ind"], errors="coerce")
df_merge["corrupt_ind"] = pd.to_numeric(df_merge["corrupt_ind"], errors="coerce")
df_merge["lawrule_ind"] = pd.to_numeric(df_merge["lawrule_ind"], errors="coerce")
df_year = df_merge[df_merge["year"] == year].copy()
# Merge geometry and data for the selected year
africa_map = africa_split.merge(
    df_year,
    left_on="NAME",
    right_on="country_name_ne",
    how="left",
)
africa_map["plot_val"] = pd.to_numeric(africa_map["elect_dem_ind"], errors="coerce")
# Compute representative points for labels (if needed)
africa_map["label_pt"] = africa_map.geometry.representative_point()
africa_map["label_x"] = africa_map["label_pt"].x
africa_map["label_y"] = africa_map["label_pt"].y
africa_map["label_txt"] = africa_map["plot_val"].map(lambda v: "" if pd.isna(v) else f"{v:.3f}")

# %% Map settings
############################################################
# CREATE INTERACTIVE PLOTLY MAP
############################################################
SIMPLIFY_TOLERANCE = 0.02   # try 0.01–0.05 if needed
N_BINS = 9                 # discrete color steps

# Output file: the page published by GitHub Pages (docs/index.html in this repo).
# Before committing, compare it with the previous version in VS Code's Source Control view.
try:
    REPO_DIR = Path(__file__).resolve().parent
except NameError:            # __file__ is not defined when running cell by cell
    REPO_DIR = Path.cwd()
out_html = REPO_DIR / "docs" / "index.html"

# Small island states get a faint ring around them, so their label shows when
# hovering anywhere inside the ring instead of only on the tiny island itself.
# (country name as in Natural Earth, ring centre lon/lat, ring diameter in pixels)
# The rings are drawn as shapes on the map, so they grow and shrink when zooming.
ISLAND_RINGS = [
    ("Cabo Verde",            -23.9,  16.0,  240),
    ("São Tomé and Principe",   6.95,  0.85, 170),
    ("Comoros",                43.85, -11.9,  140),
    ("Mauritius",              57.6,  -20.25, 210),
    ("Seychelles",             55.55,  -4.6,  210),
    ("Zanzibar",               39.6,   -5.7,  110),
]

# Build the rings as circles in the map's own projection (Equal Earth, EPSG:8857),
# so they look round on the map, then convert them back to longitude/latitude.
ring_shapes = (
    gpd.GeoSeries(
        gpd.points_from_xy([r[1] for r in ISLAND_RINGS], [r[2] for r in ISLAND_RINGS]),
        crs=4326,
    )
    .to_crs("EPSG:8857")
    .buffer([r[3] * 1000 for r in ISLAND_RINGS])
    .to_crs(4326)
)
ring_geojson = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            # orient(..., -1) = clockwise outline, the direction Plotly's map needs
            "geometry": mapping(orient(shape, sign=-1.0)),
            "properties": {"name": name},
        }
        for (name, *_), shape in zip(ISLAND_RINGS, ring_shapes)
    ],
}

regime_names = {
    0: "Closed Autocracy",
    1: "Electoral Autocracy",
    2: "Electoral Democracy",
    3: "Liberal Democracy",
}
# %% Build geometry and hover text
# 1) Build a "base" GeoDataFrame for geometry only (stable across years)
base_geo = africa_split[["NAME", "geometry"]].copy()
base_geo = base_geo.to_crs(epsg=4326)
base_geo["geometry"] = base_geo["geometry"].simplify(SIMPLIFY_TOLERANCE, preserve_topology=True)
base_geo = base_geo.reset_index(drop=True)
base_geo["plot_id"] = base_geo.index.astype(str)
# Convert base geometry to GeoJSON for Plotly
geojson = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": mapping(row.geometry),
            "properties": {"plot_id": row.plot_id},
        }
        for _, row in base_geo.iterrows()
    ],
}
# 2) Prepare democracy data for all years (for animation)
df_all = df.copy()
df_all["year"] = pd.to_numeric(df_all["year"], errors="coerce").astype("Int64")
df_all["elect_dem_ind"] = pd.to_numeric(df_all["elect_dem_ind"], errors="coerce")
df_all["regime"] = pd.to_numeric(df_all["regime"], errors="coerce")
# Ensure mapped name exists
if "country_name_ne" not in df_all.columns:
    raise RuntimeError("df_all must have country_name_ne (apply name_mapping step first).")
years = sorted([int(y) for y in df_all["year"].dropna().unique().tolist()])
if not years:
    raise RuntimeError("No valid years found in df_all['year'].")
# Helper: Format index for hover text
def fmt_index(v):
    if pd.isna(v):
        return "No data"
    return f"{v:.3f}"
# Helper: Build hover text for each country
def build_hover(country, elect, regime, year):
    reg_name = regime_names.get(int(regime), "No data") if pd.notna(regime) else "No data"
    return (
        f"<b>{country}</b><br>"
        f"Electoral Democracy Index: {fmt_index(elect)}<br>"
        f"Regime Type: {reg_name}<br>"
        f"Year: {year}"
    )
# Helper: Discretize values into bins for color mapping
def discretize(values, edges):
    b = np.digitize(values, edges, right=True) - 1
    b = np.clip(b, 0, len(edges) - 2)
    return b
# Helper: pick the hover texts of the ring islands (in ISLAND_RINGS order)
ring_rows = []
for name, *_ in ISLAND_RINGS:
    matches = base_geo.index[base_geo["NAME"] == name]
    if len(matches) == 0:
        raise RuntimeError(f"Island '{name}' not found in base_geo['NAME'] - check the spelling.")
    ring_rows.append(matches[0])

def ring_hover(hover):
    return np.array([hover[i] for i in ring_rows]).reshape(-1, 1)

# %% Build animation frames
# 4) Build animation frames (one per year)
#    Each frame has its own color bins for better contrast
frames = []
first_year = years[-1]  # Start at most recent year by default
for y in years:
    df_y = df_all[df_all["year"] == y][["country_name_ne", "elect_dem_ind", "regime"]].copy()
    m = base_geo.merge(df_y, left_on="NAME", right_on="country_name_ne", how="left")
    NO_DATA_BIN = N_BINS  # Extra bin for missing data (grey)
    m["is_no_data"] = m["elect_dem_ind"].isna() | m["NAME"].str.contains("W\\. Sahara|Western Sahara", case=False, na=False)
    obs_min = float(m["elect_dem_ind"].min())
    obs_max = float(m["elect_dem_ind"].max())
    if not np.isfinite(obs_min) or not np.isfinite(obs_max) or obs_min == obs_max:
        obs_min, obs_max = 0.0, 1.0
    bin_edges = np.linspace(obs_min, obs_max, N_BINS + 1)
    z_for_color = discretize(m["elect_dem_ind"].to_numpy(), bin_edges)
    z_for_color = np.where(m["is_no_data"].to_numpy(), NO_DATA_BIN, z_for_color)
    hover = [
        build_hover(row["NAME"], row["elect_dem_ind"], row["regime"], y)
        for _, row in m.iterrows()
    ]
    frames.append(
        go.Frame(
            name=str(y),
            data=[
                go.Choropleth(
                    z=z_for_color,
                    customdata=np.array(hover).reshape(-1, 1),
                ),
                # Island rings: same hover text as the islands, updated every year
                go.Choropleth(customdata=ring_hover(hover)),
            ],
            traces=[0, 1],
            layout=go.Layout(
                title=dict(text=f"Electoral Democracy in Africa ({y})")
            ),
        )
    )
# %% Create the figure
# 5) Create the initial Plotly figure (use first_year frame's data)
init_frame = next(f for f in frames if f.name == str(first_year))
init_z = init_frame.data[0]["z"]
init_customdata = init_frame.data[0]["customdata"]
init_ring_customdata = init_frame.data[1]["customdata"]
# Build color scale: reversed Viridis for bins (yellow = low, dark purple = high), grey for missing data
colorscale_grey = [
    [i/(N_BINS), c]
    for i, c in enumerate(
        px.colors.sample_colorscale(
            "Viridis_r",
            [i/(N_BINS-1) for i in range(N_BINS)]
        )
    )
]
colorscale_grey += [[1.0, "#9F9FA9"]]
fig = go.Figure(
    data=[
        go.Choropleth(
            geojson=geojson,
            locations=base_geo["plot_id"],
            featureidkey="properties.plot_id",
            z=init_z,
            zmin=0,
            zmax=N_BINS,
            colorscale=colorscale_grey,
            marker_line_color="black",
            marker_line_width=0.3,
            customdata=init_customdata,
            hovertemplate="%{customdata[0]}<extra></extra>",
            showscale=True,
            colorbar=dict(
                title="Electoral<br>Democracy<br>Index",
                x=0.88,
                xanchor="left",
                y=0.45,
                yanchor="middle",
                len=0.75,
                thickness=35,
                tickmode="array",
                tickvals=[1, 2, 3, 4, 5, 6, 7, 8],
                ticktext=["0.1","0.2","0.3","0.4","0.5","0.6","0.7","0.8"],
            ),
        ),
        # Faint rings around small island states (see ISLAND_RINGS above)
        go.Choropleth(
            geojson=ring_geojson,
            locations=[r[0] for r in ISLAND_RINGS],
            featureidkey="properties.name",
            z=[0] * len(ISLAND_RINGS),
            colorscale=[[0, "rgba(0,0,0,0)"], [1, "rgba(0,0,0,0)"]],  # see-through inside
            showscale=False,
            marker_line_color="rgba(51,51,51,0.45)",
            marker_line_width=1,
            customdata=init_ring_customdata,
            hovertemplate="%{customdata[0]}<extra></extra>",
        ),
    ],
    frames=frames
)
# Set map projection and appearance
fig.update_geos(
    projection_type="equal earth",
    visible=False,
    showcountries=False,
    showcoastlines=False,
    bgcolor="#F5F5F5",
    lonaxis=dict(range=[-27, 60]),  # -27 (not -25) so the Cabo Verde ring is not cut off
    lataxis=dict(range=[-40, 40]),
)
# %% Layout: buttons, slider, title, subtitle
# Add play/pause buttons and slider for animation
fig.update_layout(
    updatemenus=[
        dict(
            type="buttons",
            direction="right",
            x=0.05,
            y=1,
            yanchor="top",
            showactive=False,
            pad={"r": 10, "t": 10},
            buttons=[
                dict(
                    label="Play",
                    method="animate",
                    args=[None, {"frame": {"duration": 600, "redraw": True}, "fromcurrent": True}],
                ),
                dict(
                    label="Pause",
                    method="animate",
                    args=[[None], {"frame": {"duration": 0, "redraw": False}, "mode": "immediate"}],
                ),
            ],
        )
    ],
    sliders=[
        dict(
            active=len(years) - 1,
            x=0.11,
            y=1,
            yanchor="bottom",
            len=0.85,
            pad={"t": 0, "b": 14},
            currentvalue={"visible": False},
            steps=[
                dict(
                    method="animate",
                    label=str(y),
                    args=[[str(y)], {"frame": {"duration": 0, "redraw": True}, "mode": "immediate"}],
                )
                for y in years
            ],
        )
    ],
    title=dict(
        text=f"Electoral Democracy in Africa ({first_year})",
        x=0.51,
        yref="container",
        y=1,
        pad=dict(t=14),
        xanchor="center",
        yanchor="top",
        font=dict(size=18),
    ),
    annotations=[
        dict(
            text="Hover to preview • Click to pin label • Use slider to change year",
            xref="paper",
            yref="paper",
            x=0.5,
            y=1,
            yanchor="bottom",
            yshift=88,
            showarrow=False,
            font=dict(size=14),
            xanchor="center",
        )
    ],
    margin=dict(l=15, r=15, t=145, b=15),
    paper_bgcolor="#FFEBDE",
    hoverlabel=dict(
        bgcolor="#F0F0F0",
        font=dict(
            size=14,
            family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif",
            color="black",
        ),
        bordercolor="#333",
        align="left",
    ),
)
# %% Save the map as HTML and add the custom features
# Save the interactive map to HTML and inject custom JS for click-to-pin labels
fig.write_html(
    out_html,
    include_plotlyjs="cdn",
    config={"scrollZoom": True, "displayModeBar": False, "responsive": True},
    auto_play=False
)

# --- Click-to-pin script injection (minimal + robust) ---
click_pin_script = r"""
<!-- Click-to-pin labels enabled -->
<style>
  .pin-label {
    position: absolute;
    background: rgba(240,240,240,0.55);
    border: 1px solid #333;
    border-radius: 6px;
    padding: 8px 10px;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
    font-size: 14px;
    color: #000;
    pointer-events: auto;
    max-width: 280px;
    z-index: 9999;
    box-shadow: 0 2px 10px rgba(0,0,0,0.35);
    cursor: move; 
  }
  .pin-close {
    float: right;
    cursor: pointer;
    font-weight: 700;
    margin-left: 8px;
  }
</style>

<script>
(function () {
  function ready(fn) {
    if (document.readyState !== 'loading') fn();
    else document.addEventListener('DOMContentLoaded', fn);
  }

  ready(function () {
    const gd = document.querySelector('.plotly-graph-div');
    if (!gd) return;

    // ensure container is position:relative so absolute labels anchor correctly
    const container = gd.parentElement;
    if (container && getComputedStyle(container).position === 'static') {
      container.style.position = 'relative';
    }

    // store pinned labels by a stable key
    const pinned = new Map();

    // -- Drag and drop variables and listeners --
    let dragEl = null;
    let dragStartX = 0;
    let dragStartY = 0;
    let initialLeft = 0;
    let initialTop = 0;

    document.addEventListener('mousedown', function(e) {
      const pin = e.target.closest('.pin-label');
      if (!pin || e.target.className === 'pin-close') return;
      dragEl = pin;
      dragStartX = e.clientX;
      dragStartY = e.clientY;
      initialLeft = parseInt(dragEl.style.left || 0, 10);
      initialTop = parseInt(dragEl.style.top || 0, 10);
      dragEl.style.cursor = 'grabbing';
      e.preventDefault(); // prevent accidental text highlighting
    });

    document.addEventListener('mousemove', function(e) {
      if (!dragEl) return;
      const dx = e.clientX - dragStartX;
      const dy = e.clientY - dragStartY;
      dragEl.style.left = (initialLeft + dx) + 'px';
      dragEl.style.top = (initialTop + dy) + 'px';
    });

    document.addEventListener('mouseup', function() {
      if (dragEl) {
        dragEl.style.cursor = 'move';
        dragEl = null;
      }
    });

    function makeKey(pt) {
      // Key = the label's HTML text (country + values + year). Clicking an island
      // and then its ring gives the same key, so the label is not pinned twice.
      const content = (pt.customdata && pt.customdata[0]) ? pt.customdata[0] : (pt.text || '');
      return content;
    }

    function addPin(pt) {
      const key = makeKey(pt);
      if (pinned.has(key)) {
        // Clicking an already pinned country again removes its label
        const existing = pinned.get(key);
        if (existing) existing.remove();
        pinned.delete(key);
        return;
      }

      // Prefer the customdata hover HTML string
      const html = (pt.customdata && pt.customdata[0]) ? pt.customdata[0] : (pt.text || 'No data');

      // Create label element
      const div = document.createElement('div');
      div.className = 'pin-label';

      const close = document.createElement('span');
      close.className = 'pin-close';
      close.innerHTML = '×';
      
      // Stop drag events from swallowing the click, and delete from screen immediately
      close.onpointerdown = function(e) {
        e.stopPropagation();
        e.preventDefault();
        div.remove();
        pinned.delete(key);
      };
      // Fallback
      close.onclick = function(e) {
        e.stopPropagation();
        div.remove();
        pinned.delete(key);
      };

      div.appendChild(close);

      const body = document.createElement('div');
      body.innerHTML = html;
      div.appendChild(body);

      // Position near the click event (fallback: center)
      const x = (pt.event && pt.event.clientX) ? pt.event.clientX : (window.innerWidth / 2);
      const y = (pt.event && pt.event.clientY) ? pt.event.clientY : (window.innerHeight / 2);

      // Convert viewport coords to container coords
      const rect = container.getBoundingClientRect();
      div.style.left = (x - rect.left + 10) + 'px';
      div.style.top  = (y - rect.top + 10) + 'px';

      container.appendChild(div);
      pinned.set(key, div);
    }

    gd.on('plotly_click', function (data) {
      // Disable click-to-pin on touch devices to prevent double labels
      if ('ontouchstart' in window || navigator.maxTouchPoints > 0) return;
      
      if (!data || !data.points || !data.points.length) return;
      const pt = data.points[0];
      addPin(pt);
    });

    // --- Refresh hover label dynamically during animation playback ---
    let lastX = 0;
    let lastY = 0;
    let isMouseOver = false;

    // 1. Track the exact mouse pixel coordinates
    gd.addEventListener('mousemove', function(e) {
      lastX = e.clientX;
      lastY = e.clientY;
      isMouseOver = true;
    });

    // 2. Stop tracking if the mouse leaves the graph area
    gd.addEventListener('mouseleave', function() {
      isMouseOver = false;
    });

    // 3. When a new animation frame plays, simulate a real mouse movement
    gd.on('plotly_animatingframe', function() {
      if (isMouseOver) {
        // Wait 100ms for the new frame's data to finish drawing on the screen
        setTimeout(function() {
          // Find whatever parts of the map are directly under the mouse right now
          const el = document.elementFromPoint(lastX, lastY);
          if (el) {
            // Fake a mouse movement event on that exact spot
            el.dispatchEvent(new MouseEvent('mousemove', {
              clientX: lastX,
              clientY: lastY,
              bubbles: true
            }));
          }
        }, 100); 
      }
    });

    console.log("✅ Click-to-pin enabled: click country to pin/unpin label.");
  });
})();
</script>
"""

open_full_page_button_script = """
<style>
  #open-fullpage-btn{
    position: fixed;
    top: 12px;
    right: 12px;
    z-index: 9999;
    padding: 8px 10px;
    font: 14px/1.2 Arial, sans-serif;
    background: rgba(255,255,255,0.85);
    border: 1px solid rgba(0,0,0,0.25);
    border-radius: 6px;
    cursor: pointer;
  }
  #open-fullpage-btn:hover{
    background: rgba(255,255,255,0.98);
  }
</style>

<button id="open-fullpage-btn" type="button" title="Open in a new tab">
  Open full page ↗
</button>

<script>
  (function () {
    var btn = document.getElementById('open-fullpage-btn');
    if (!btn) return;

    // Only show the button when embedded (inside an iframe).
    // If opened directly (top-level window), hide it.
    var embedded = (window.self !== window.top);
    if (!embedded) {
      btn.style.display = 'none';
      return;
    }

    btn.addEventListener('click', function () {
      window.open(window.location.href, '_blank', 'noopener');
    });
  })();
</script>
"""

# --- Fullscreen button (shown only when the page is opened directly, not inside the blog's iframe) ---
fullscreen_controls_script = r"""
<script>
(function () {
  let initialGeo = null;

  function initControls() {
    const gd = document.getElementsByClassName('plotly-graph-div')[0];
    if (!gd || !window.Plotly) {
      setTimeout(initControls, 100);
      return;
    }

    const embedded = (window.self !== window.top);
    if (embedded) return;

    if (document.getElementById('mapControls')) return;

    // Wait for initial render, then capture the geo state
    setTimeout(function() {
      if (gd.layout && gd.layout.geo) {
        initialGeo = JSON.parse(JSON.stringify(gd.layout.geo));
      }
    }, 500);

    const container = document.createElement('div');
    container.id = 'mapControls';
    Object.assign(container.style, {
      position: 'fixed',
      top: '40px',
      right: '25px',
      zIndex: '10000',
      display: 'flex',
      flexDirection: 'column',
      gap: '8px',
      pointerEvents: 'auto'
    });

    if (window.innerWidth < 600) {
      container.style.top = '6vh';
      container.style.right = '3vw';
      container.style.flexDirection = 'row';
    }

    document.body.appendChild(container);

    const fsBtn = document.createElement('button');
    fsBtn.id = 'fullscreenButton';
    fsBtn.type = 'button';
    fsBtn.textContent = '⛶';
    fsBtn.title = 'Toggle fullscreen';

    const styleButton = (btn) => {
      Object.assign(btn.style, {
        background: 'rgba(255, 255, 255, 0.95)',
        border: '1px solid #333',
        borderRadius: '6px',
        padding: '8px 12px',
        fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif',
        fontSize: '14px',
        fontWeight: '600',
        color: '#333',
        cursor: 'pointer',
        boxShadow: '0 2px 6px rgba(0,0,0,0.15)',
        transition: 'all 0.2s',
        minWidth: '20px',
        textAlign: 'center'
      });

      btn.addEventListener('mouseenter', function() {
        this.style.background = 'rgba(255, 255, 255, 1)';
        this.style.boxShadow = '0 3px 10px rgba(0,0,0,0.25)';
        this.style.transform = 'translateY(-1px)';
      });

      btn.addEventListener('mouseleave', function() {
        this.style.background = 'rgba(255, 255, 255, 0.95)';
        this.style.boxShadow = '0 2px 6px rgba(0,0,0,0.15)';
        this.style.transform = 'translateY(0)';
      });
    };

    styleButton(fsBtn);

    container.appendChild(fsBtn);

    fsBtn.addEventListener('click', function() {
      const fullscreenElement = document.fullscreenElement || document.webkitFullscreenElement || document.msFullscreenElement;

      if (!fullscreenElement) {
        if (document.documentElement.requestFullscreen) {
          document.documentElement.requestFullscreen();
        } else if (document.documentElement.webkitRequestFullscreen) {
          document.documentElement.webkitRequestFullscreen();
        } else if (document.documentElement.msRequestFullscreen) {
          document.documentElement.msRequestFullscreen();
        }
      } else {
        if (document.exitFullscreen) {
          document.exitFullscreen();
        } else if (document.webkitExitFullscreen) {
          document.webkitExitFullscreen();
        } else if (document.msExitFullscreen) {
          document.msExitFullscreen();
        }
      }
    });

    function handleFullscreenChange() {
      const fullscreenElement = document.fullscreenElement || document.webkitFullscreenElement || document.msFullscreenElement;

      if (fullscreenElement) {
        container.style.zIndex = '2147483647';
        fsBtn.textContent = '✕';
        fsBtn.title = 'Exit fullscreen';
      } else {
        container.style.zIndex = '10000';
        fsBtn.textContent = '⛶';
        fsBtn.title = 'Toggle fullscreen';
      }
    }

    document.addEventListener('fullscreenchange', handleFullscreenChange);
    document.addEventListener('webkitfullscreenchange', handleFullscreenChange);
    document.addEventListener('MSFullscreenChange', handleFullscreenChange);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initControls);
  } else {
    initControls();
  }
})();
</script>
"""

# --- Phone layout and touch gestures (used on screens narrower than 600 px) ---
phone_layout_script = r"""
<!-- Phone layout and touch gestures -->
<style>
  /* Phones (narrow screens): HTML buttons sit in the Play/Pause row, on the right */
  @media (max-width: 599px) {
    #open-fullpage-btn { top: 62px !important; right: 8px !important; padding: 6px 9px !important; font-size: 13px !important; }
    #mapControls       { top: 60px !important; right: 8px !important; }
  }
  /* Devices that cannot show a web page fullscreen (iPhones): hide the fullscreen button */
  .no-fullscreen #mapControls { display: none !important; }

  .map-touch-hint {
    position: fixed; display: flex; align-items: center; justify-content: center;
    text-align: center; padding: 0 24px; box-sizing: border-box;
    background: rgba(0, 0, 0, 0.45); color: #fff;
    font: 600 16px/1.35 -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif;
    pointer-events: none; opacity: 0; transition: opacity 0.25s; z-index: 9998;
  }
  .map-touch-hint.show { opacity: 1; }
</style>

<script>
(function () {
  const PHONE_MAX_WIDTH = 600;                       // below this width, use the phone layout
  const embedded = (window.self !== window.top);     // true inside the blog's iframe

  if (!(document.fullscreenEnabled || document.webkitFullscreenEnabled)) {
    document.documentElement.classList.add('no-fullscreen');
  }

  function whenReady(fn) {
    const gd = document.querySelector('.plotly-graph-div');
    if (gd && window.Plotly && gd._fullLayout && gd._fullLayout.geo && gd.querySelector('.geo rect')) fn(gd);
    else setTimeout(function () { whenReady(fn); }, 100);
  }

  // Read / copy values at paths like "sliders[0].pad"
  function getPath(obj, path) {
    return path.replace(/\[(\d+)\]/g, '.$1').split('.').reduce(function (o, k) { return o == null ? undefined : o[k]; }, obj);
  }
  const copy = function (v) { return v === undefined ? null : JSON.parse(JSON.stringify(v)); };

  whenReady(function (gd) {
    // ------------------------------------------------------------------
    // 1. Phone layout
    // ------------------------------------------------------------------
    const T = 156;     // space above the map: title, subtitle, buttons, slider (px)
    const SIDE = 8;    // left/right margin (px)
    const B = 10;      // bottom margin (px)
    const frame = gd.querySelector('.geo rect').getBoundingClientRect();
    const MAP_RATIO = frame.height / frame.width;    // height/width of the map frame

    const yearLabels = gd.layout.sliders[0].steps.map(function (s) { return s.label; });

    function phoneLayout() {
      const W = gd._fullLayout.width, H = gd._fullLayout.height;
      const plotW = W - 2 * SIDE, plotH = H - T - B;
      const mapH = Math.min(plotW * MAP_RATIO, plotH - 70);     // keep ~70 px for the colour bar
      const mapBottom = 1 - mapH / plotH;                         // in plot-area fractions
      const lay = {
        'margin': { l: SIDE, r: SIDE, t: T, b: B, autoexpand: false },
        'geo.domain': { x: [0, 1], y: [mapBottom, 1] },
        'title.font.size': 16,
        'title.pad': { t: 10 },
        'annotations[0].text': 'Tap a country • Use the slider to change year',
        'annotations[0].font.size': 12,
        'annotations[0].yshift': T - 58,
        'updatemenus[0].x': 0,
        'updatemenus[0].xanchor': 'left',
        'updatemenus[0].y': 1,
        'updatemenus[0].yanchor': 'bottom',
        'updatemenus[0].pad': { t: 0, b: T - 96, l: 0, r: 0 },
        'updatemenus[0].font.size': 14,
        'sliders[0].x': 0,
        'sliders[0].len': 1,
        'sliders[0].y': 1,
        'sliders[0].yanchor': 'bottom',
        'sliders[0].pad': { t: 0, b: 6, l: 14, r: 14 },
        'sliders[0].font.size': 11,
      };
      yearLabels.forEach(function (lab, k) { lay['sliders[0].steps[' + k + '].label'] = "'" + lab.slice(2); });
      const cb = {
        'colorbar.orientation': 'h',
        'colorbar.x': 0.5, 'colorbar.xanchor': 'center',
        'colorbar.y': mapBottom - 14 / plotH, 'colorbar.yanchor': 'top',
        'colorbar.len': 0.92, 'colorbar.lenmode': 'fraction',
        'colorbar.thickness': 12,
        'colorbar.title.text': 'Electoral Democracy Index',
        'colorbar.title.side': 'top',
        'colorbar.title.font.size': 12,
        'colorbar.tickfont.size': 11,
      };
      return { lay: lay, cb: cb };
    }

    // Remember the desktop values of everything the phone layout changes
    const sample = phoneLayout();
    const desktop = { lay: {}, cb: {} };
    Object.keys(sample.lay).forEach(function (k) { desktop.lay[k] = copy(getPath(gd.layout, k)); });
    Object.keys(sample.cb).forEach(function (k) { desktop.cb[k] = copy(getPath(gd.data[0], k)); });
    desktop.lay['margin'] = copy(gd.layout.margin);
    desktop.lay['geo.domain'] = { x: [0, 1], y: [0, 1] };

    let mode = null;
    function applyLayout() {
      const phone = window.innerWidth < PHONE_MAX_WIDTH;
      if (!phone && mode === 'desktop') return;
      const v = phone ? phoneLayout() : desktop;
      const cb = {}; Object.keys(v.cb).forEach(function (k) { cb[k] = [v.cb[k]]; });
      mode = phone ? 'phone' : 'desktop';
      // Plotly cannot turn an existing colour bar from vertical to horizontal (or back)
      // in place, so it is removed first and drawn again with the new settings.
      cb.showscale = [true];
      Plotly.restyle(gd, { showscale: false }, [0]).then(function () {
        return Plotly.update(gd, cb, v.lay, [0]);
      });
    }
    applyLayout();
    let resizeTimer = null;
    window.addEventListener('resize', function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(applyLayout, 250);
    });

    // ------------------------------------------------------------------
    // 2. Touch gestures on the map
    //    Blog (iframe): one finger scrolls the page, two fingers move/zoom the map
    //    Full page:     one finger moves the map, two fingers zoom it
    //    Both:          the page itself never zooms from gestures on the map;
    //                   a double tap resets the map view
    // ------------------------------------------------------------------
    gd.style.touchAction = embedded ? 'pan-x pan-y' : 'none';

    const mapBox = function () { return gd.querySelector('.geo rect').getBoundingClientRect(); };
    const inMap = function (t) {
      const r = mapBox();
      return t.clientX >= r.left && t.clientX <= r.right && t.clientY >= r.top && t.clientY <= r.bottom;
    };

    const hint = document.createElement('div');
    hint.className = 'map-touch-hint';
    hint.textContent = 'Use two fingers to move the map';
    document.body.appendChild(hint);
    let hintTimer = null;
    function showHint() {
      const r = mapBox();
      Object.assign(hint.style, { left: r.left + 'px', top: r.top + 'px', width: r.width + 'px', height: r.height + 'px' });
      hint.classList.add('show');
      clearTimeout(hintTimer);
      hintTimer = setTimeout(function () { hint.classList.remove('show'); }, 1200);
    }

    function resetView() {
      const v = gd._fullLayout.geo._subplot.viewInitial, upd = {};
      Object.keys(v).forEach(function (k) { upd['geo.' + k] = v[k]; });
      Plotly.relayout(gd, upd);
    }

    let one = null;        // single-finger touch that started on the map
    let lastTap = null;    // time and place of the previous tap

    window.addEventListener('touchstart', function (e) {
      if (e.touches.length === 1 && inMap(e.touches[0])) {
        one = { x: e.touches[0].clientX, y: e.touches[0].clientY, t: Date.now(), moved: false };
        // Second tap of a double tap: handled here only (Plotly's own double-tap
        // handling throws an error on touch screens)
        one.second = !!(lastTap && one.t - lastTap.t < 350 &&
                        Math.abs(one.x - lastTap.x) + Math.abs(one.y - lastTap.y) < 30);
        if (one.second) e.stopImmediatePropagation();
      } else if (e.touches.length >= 2) {
        one = null;
      }
    }, { capture: true, passive: false });

    window.addEventListener('touchmove', function (e) {
      if (e.touches.length >= 2) {
        if (inMap(e.touches[0]) || inMap(e.touches[1])) e.preventDefault();   // no page zoom/scroll
        return;
      }
      if (!one) return;
      const t = e.touches[0];
      if (Math.abs(t.clientX - one.x) + Math.abs(t.clientY - one.y) > 10) {
        if (embedded && !one.moved) showHint();
        one.moved = true;
      }
      // In the blog, Plotly must not see one-finger movement: the page scrolls instead
      if (embedded) e.stopImmediatePropagation();
    }, { capture: true, passive: false });

    window.addEventListener('touchend', function (e) {
      if (!one) return;
      const tap = !one.moved && (Date.now() - one.t) < 400;
      if (one.second) {
        e.stopImmediatePropagation();
        e.preventDefault();          // no extra click from the second tap
        lastTap = null;
        if (tap) resetView();
      } else if (tap) {
        lastTap = { t: Date.now(), x: one.x, y: one.y };
      }
      one = null;
    }, { capture: true, passive: false });

    // iPhone/iPad: block Safari's own pinch-zoom when the gesture is on the map
    document.addEventListener('gesturestart', function (e) { if (gd.contains(e.target)) e.preventDefault(); }, { passive: false });
  });
})();
</script>
"""

# --- Page title, favicon and phone viewport setting for the browser tab ---
head_extras = (
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    "<title>Democracy in Africa</title>"
    '<link rel="icon" type="image/png" '
    'href="https://sleuthingmaps.com/wp-content/uploads/2025/11/cropped-globe-with-hat-icon1-cutout-3-192x192.png">'
)

p = Path(out_html)
html = p.read_text(encoding="utf-8")

if "Click-to-pin labels enabled" not in html:
    html = html.replace("<head>", "<head>\n" + head_extras, 1)
    html = html.replace(
        "</body>",
        click_pin_script + "\n" + open_full_page_button_script + "\n" + fullscreen_controls_script
        + "\n" + phone_layout_script + "\n</body>"
    )
    p.write_text(html, encoding="utf-8")

print(f"✅ Saved {p}")
webbrowser.open(p.resolve().as_uri())

# %%
