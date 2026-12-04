import json
from pathlib import Path
import folium


def render_debug_map(
    output_path: Path,
    center: list[float],
    radius_m: float,
    risk_zones: list[dict],
    avoid_pin: dict | None,
    poi_routes: list[dict],
    trigger_m: float = 2500.0,
) -> None:
    fmap = folium.Map(
        location=center,
        zoom_start=15,
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        attr="Esri",
    )

    folium.Circle(center, radius=radius_m, color="#2563eb", fill=False, dash_array="6", tooltip="4 km Offline Map Boundary").add_to(fmap)
    folium.Circle(center, radius=trigger_m, color="#64748b", fill=False, dash_array="3", tooltip="2.5 km Auto-Refresh Trigger").add_to(fmap)

    for z in risk_zones:
        folium.Circle(
            [z["lat"], z["lon"]],
            radius=z["radius_m"],
            color=z["color"],
            fill=True,
            fill_opacity=0.25,
            tooltip=f"{z['tier']} SOS Zone ({z['count']} SOS)",
        ).add_to(fmap)

    if avoid_pin:
        folium.Marker(
            [avoid_pin["lat"], avoid_pin["lon"]],
            icon=folium.Icon(color="orange", icon="exclamation-sign"),
            tooltip=avoid_pin.get("label", "Offline Avoid Pin"),
        ).add_to(fmap)

    folium.Marker(center, icon=folium.Icon(color="black", icon="user"), tooltip="You (ABESIT Start)").add_to(fmap)

    map_var = fmap.get_name()
    routes_json = json.dumps(poi_routes)

    interactive_html = f"""
    <style>
      #modoner-panel {{
        position: fixed; top: 14px; right: 14px; z-index: 9999;
        width: 360px; max-height: 92vh; overflow-y: auto;
        background: #0f172a; color: #f8fafc; padding: 14px 16px;
        border-radius: 12px; box-shadow: 0 10px 28px rgba(0,0,0,0.45);
        font-family: system-ui, -apple-system, sans-serif; font-size: 13px;
      }}
      #modoner-panel h3 {{ margin: 0 0 6px; font-size: 15px; color: #38bdf8; }}
      .legend-row, .mode-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }}
      .pill {{
        padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 600;
        cursor: pointer; border: 1px solid rgba(255,255,255,0.2); user-select: none;
      }}
      .pill.inactive {{ opacity: 0.35; }}
      .mode-btn {{
        flex: 1; padding: 6px 8px; border-radius: 6px; border: 1px solid #334155;
        background: #1e293b; color: #cbd5e1; font-weight: 600; font-size: 12px; cursor: pointer;
      }}
      .mode-btn.active {{ background: #2563eb; color: #ffffff; border-color: #3b82f6; }}
      select#poi-select {{
        width: 100%; padding: 7px; border-radius: 6px; border: 1px solid #334155;
        background: #1e293b; color: #f8fafc; margin-bottom: 10px; font-size: 12px;
      }}
      .card {{ background: #1e293b; padding: 10px 12px; border-radius: 8px; margin-bottom: 8px; }}
      .warn-box {{
        background: #78350f; color: #fef3c7; padding: 8px 10px; border-radius: 6px;
        margin-top: 8px; font-size: 11px;
      }}
      .warn-box button {{
        margin-top: 5px; padding: 4px 8px; border: none; border-radius: 4px;
        background: #f59e0b; color: #0f172a; font-weight: 700; cursor: pointer; font-size: 11px;
      }}
      .tier-badge {{
        display: inline-block; padding: 2px 8px; border-radius: 4px;
        font-weight: 700; font-size: 11px; margin-top: 4px;
      }}
      .btn-row {{ display: flex; gap: 8px; margin-top: 8px; }}
      .btn {{
        flex: 1; padding: 7px 10px; border: none; border-radius: 6px;
        font-weight: 600; cursor: pointer; font-size: 12px;
      }}
      .btn-speak {{ background: #16a34a; color: white; }}
      .btn-stop {{ background: #475569; color: white; }}
      ol.steps {{ padding-left: 18px; margin: 6px 0 0; color: #cbd5e1; font-size: 12px; }}
      ol.steps li {{ margin-bottom: 4px; }}
    </style>

    <div id="modoner-panel">
      <h3>MoDoNER Interactive ML Router</h3>
      <div class="mode-row">
        <button class="mode-btn active" id="mode-balanced">Balanced Safe</button>
        <button class="mode-btn" id="mode-urgent">Urgent Nearest</button>
      </div>
      <div class="legend-row" id="cat-filters">
        <span class="pill" data-cat="hospital" style="background:#dc2626;">Hospital</span>
        <span class="pill" data-cat="police" style="background:#1d4ed8;">Police</span>
        <span class="pill" data-cat="petrol_pump" style="background:#15803d;">Petrol Pump</span>
        <span class="pill" data-cat="hotel" style="background:#7e22ce;">Hotel</span>
      </div>
      <select id="poi-select"></select>
      <div id="route-details" class="card"></div>
    </div>

    <script>
      window.addEventListener('load', function() {{
        const map = window["{map_var}"];
        const poiRoutes = {routes_json};
        const colors = {{
          hospital: '#dc2626', police: '#1d4ed8', petrol_pump: '#15803d', hotel: '#7e22ce'
        }};
        const activeCats = new Set(['hospital', 'police', 'petrol_pump', 'hotel']);
        const markerLayer = L.layerGroup().addTo(map);
        const routeLayer = L.layerGroup().addTo(map);
        let selectedIdx = 0; // Already sorted best-first
        let activeMode = 'balanced';

        function tierStyle(tier) {{
          if (tier === 'Lower Caution') return 'background:#14532d;color:#86efac;';
          if (tier === 'Uncertain') return 'background:#78350f;color:#fde68a;';
          return 'background:#7f1d1d;color:#fca5a5;';
        }}

        function selectPoi(idx) {{
          selectedIdx = idx;
          const p = poiRoutes[idx];
          const r = p[activeMode];
          document.getElementById('poi-select').value = String(idx);
          routeLayer.clearLayers();

          if (p.shortest_coords && p.shortest_coords.length > 1) {{
            L.polyline(p.shortest_coords, {{
              color: '#ef4444', weight: 4, dashArray: '6,6', opacity: 0.85
            }}).bindTooltip('Shortest Path (' + p.shortest_length_m + 'm)').addTo(routeLayer);
          }}

          if (r.coords && r.coords.length > 1) {{
            const lineColor = activeMode === 'balanced' ? '#16a34a' : '#2563eb';
            const mlLine = L.polyline(r.coords, {{
              color: lineColor, weight: 6, opacity: 0.95
            }}).bindTooltip((activeMode === 'balanced' ? 'Balanced Safe' : 'Urgent Nearest') + ' (' + r.length_m + 'm)').addTo(routeLayer);
            map.fitBounds(mlLine.getBounds(), {{ padding: [50, 50], maxZoom: 16 }});
          }}

          const detourDiff = r.length_m - p.shortest_length_m;
          const detourNote = detourDiff > 15
            ? `<div style="color:#86efac;font-size:11px;margin-top:4px;">Detoured +${{detourDiff}}m around hazard (shortest peak caution was ${{p.shortest_peak_caution}}/100)</div>`
            : `<div style="color:#94a3b8;font-size:11px;margin-top:4px;">Direct path already avoids active hazards</div>`;

          // Warn if detour adds >1200m and suggest the #1 safest nearby alternative
          let altWarnHtml = '';
          if (detourDiff > 1200 && idx !== 0) {{
            const best = poiRoutes[0];
            altWarnHtml = `
              <div class="warn-box">
                Long detour (+${{detourDiff}}m) to bypass hazard. Closer low-caution option available:
                <b>${{best.name}}</b> (${{best[activeMode].length_m}}m · ${{best[activeMode].tier}}).<br>
                <button id="btn-jump-best">Switch to ${{best.name}}</button>
              </div>`;
          }}

          const stepsHtml = r.voice_steps.map(s => `<li>${{s}}</li>`).join('');
          document.getElementById('route-details').innerHTML = `
            <div style="font-size:11px;text-transform:uppercase;color:#38bdf8;font-weight:700;">
              ${{p.type.replace('_', ' ')}} · ${{activeMode.toUpperCase()}} MODE
            </div>
            <div style="font-size:15px;font-weight:700;margin-top:2px;">${{p.name}}</div>
            <span class="tier-badge" style="${{tierStyle(r.tier)}}">${{r.tier}} · Avg ${{r.avg_caution}}/100 (Peak ${{r.peak_caution}})</span>
            <div style="margin-top:8px;">
              <b>Walk:</b> ${{r.length_m}}m (~${{r.eta_min}} min ${{r.direction}})<br>
              <b>Factors:</b> ${{r.reasons.join(', ')}}<br>
              <b>Phone:</b> ${{p.phone || 'N/A'}} · <b>Hours:</b> ${{p.hours || 'Unverified offline'}}
            </div>
            ${{detourNote}}
            ${{altWarnHtml}}
            <div class="btn-row">
              <button class="btn btn-speak" id="btn-speak">Speak Voice Guidance</button>
              <button class="btn btn-stop" id="btn-stop">Stop</button>
            </div>
            <ol class="steps">${{stepsHtml}}</ol>
          `;

          const jumpBtn = document.getElementById('btn-jump-best');
          if (jumpBtn) jumpBtn.onclick = () => selectPoi(0);

          document.getElementById('btn-speak').onclick = () => {{
            window.speechSynthesis.cancel();
            const utter = new SpeechSynthesisUtterance(r.voice_steps.join(' '));
            utter.rate = 0.98;
            window.speechSynthesis.speak(utter);
          }};
          document.getElementById('btn-stop').onclick = () => window.speechSynthesis.cancel();
        }}

        function rebuildMarkersAndDropdown() {{
          markerLayer.clearLayers();
          const select = document.getElementById('poi-select');
          select.innerHTML = '';

          poiRoutes.forEach((p, idx) => {{
            if (!activeCats.has(p.type)) return;
            const r = p[activeMode];
            const m = L.circleMarker([p.lat, p.lon], {{
              radius: 7, color: '#ffffff', weight: 1.5,
              fillColor: colors[p.type] || '#64748b', fillOpacity: 0.95
            }}).bindTooltip(`${{p.name}} (${{p.type.replace('_', ' ')}}) — ${{r.length_m}}m · ${{r.tier}}`);
            m.on('click', () => selectPoi(idx));
            m.addTo(markerLayer);

            const opt = document.createElement('option');
            opt.value = String(idx);
            opt.textContent = `#${{idx + 1}} [${{p.type.replace('_', ' ').toUpperCase()}}] ${{p.name}} (${{r.length_m}}m · ${{r.tier}})`;
            select.appendChild(opt);
          }});

          select.onchange = (e) => selectPoi(parseInt(e.target.value, 10));
          selectPoi(selectedIdx);
        }}

        document.getElementById('mode-balanced').onclick = () => {{
          activeMode = 'balanced';
          document.getElementById('mode-balanced').classList.add('active');
          document.getElementById('mode-urgent').classList.remove('active');
          rebuildMarkersAndDropdown();
        }};
        document.getElementById('mode-urgent').onclick = () => {{
          activeMode = 'urgent';
          document.getElementById('mode-urgent').classList.add('active');
          document.getElementById('mode-balanced').classList.remove('active');
          rebuildMarkersAndDropdown();
        }};

        document.querySelectorAll('#cat-filters .pill').forEach(pill => {{
          pill.onclick = () => {{
            const cat = pill.getAttribute('data-cat');
            if (activeCats.has(cat)) {{
              if (activeCats.size === 1) return;
              activeCats.delete(cat);
              pill.classList.add('inactive');
            }} else {{
              activeCats.add(cat);
              pill.classList.remove('inactive');
            }}
            rebuildMarkersAndDropdown();
          }};
        }});

        rebuildMarkersAndDropdown();
      }});
    </script>
    """

    fmap.get_root().html.add_child(folium.Element(interactive_html))
    fmap.save(str(output_path))