// Mycodo statistics viewer: theme switch and charts (Apache ECharts).
// The page puts its chart data in <script id="chart-data" type="application/json">.
(function () {
  'use strict';

  const root = document.documentElement;
  const isDark = () => root.dataset.theme === 'dark' ||
    (!root.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches);
  const css = name => getComputedStyle(root).getPropertyValue(name).trim();
  const fmt = n => n == null ? '–' : Number(n).toLocaleString();
  const pct = (a, b) => b ? Math.round(100 * a / b) : 0;

  const dataEl = document.getElementById('chart-data');
  const data = dataEl ? JSON.parse(dataEl.textContent) : null;
  let charts = [];
  let weeklyMode = 'total';
  let mapReady = null;

  document.getElementById('theme').addEventListener('click', () => {
    root.dataset.theme = isDark() ? 'light' : 'dark';
    try { localStorage.setItem('theme', root.dataset.theme); } catch (e) {}
    draw();
  });
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', draw);
  window.addEventListener('resize', () => charts.forEach(c => c.resize()));

  // Mycodo 8: search and filter the module types table
  const moduleFilter = document.getElementById('module-filter');
  if (moduleFilter) {
    const search = moduleFilter.querySelector('input');
    const kind = moduleFilter.querySelector('select');
    const rows = document.querySelectorAll('#module-table tbody tr[data-kind]');
    const apply = () => {
      const q = search.value.trim().toLowerCase();
      let shown = 0;
      rows.forEach(r => {
        r.hidden = (kind.value && r.dataset.kind !== kind.value) || (q && !r.textContent.toLowerCase().includes(q));
        if (!r.hidden) shown++;
      });
      document.getElementById('module-none').hidden = shown > 0 || !rows.length;
    };
    search.addEventListener('input', apply);
    kind.addEventListener('change', apply);
  }

  // Installs page: apply a filter as soon as it changes
  const filters = document.getElementById('filters');
  if (filters) filters.querySelectorAll('select').forEach(s => s.addEventListener('change', () => filters.submit()));

  function chart(id, option) {
    const el = document.getElementById(id);
    if (!el) return null;
    const c = echarts.init(el, isDark() ? 'dark' : null);
    c.setOption(Object.assign({ backgroundColor: 'transparent', animationDuration: 300,
      textStyle: { fontFamily: 'system-ui, sans-serif' } }, option));
    charts.push(c);
    return c;
  }

  function barChart(id, pairs, total, color) {
    const rows = pairs.slice().reverse();
    chart(id, {
      grid: { left: 8, right: 78, top: 6, bottom: 6, containLabel: true },
      xAxis: { type: 'value', show: false },
      yAxis: { type: 'category', data: rows.map(r => r[0]), axisTick: { show: false }, axisLine: { show: false },
        axisLabel: { color: css('--text') } },
      tooltip: { trigger: 'item', formatter: p => `${p.name}: ${fmt(p.value)} installs (${pct(p.value, total)}%)` },
      series: [{ type: 'bar', data: rows.map(r => r[1]), barMaxWidth: 18,
        itemStyle: { color: color, borderRadius: [0, 3, 3, 0] },
        label: { show: true, position: 'right', color: css('--muted'), formatter: p => `${fmt(p.value)} · ${pct(p.value, total)}%` } }]
    });
  }

  function weeklyChart() {
    const sub = document.getElementById('weekly-sub');
    if (weeklyMode === 'total') {
      sub.textContent = 'Installs that reported at least once in each week';
      const accent = css('--accent');
      chart('chart-weekly', {
        grid: { left: 8, right: 16, top: 12, bottom: 50, containLabel: true },
        tooltip: { trigger: 'axis', valueFormatter: v => fmt(v) + ' installs' },
        xAxis: { type: 'time' },
        yAxis: { type: 'value', splitLine: { lineStyle: { color: css('--border') } } },
        dataZoom: [{ type: 'inside' }, { type: 'slider', height: 22, bottom: 8 }],
        series: [{ type: 'line', data: data.weekly, showSymbol: false, lineStyle: { width: 2, color: accent },
          areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1,
            [{ offset: 0, color: accent + '55' }, { offset: 1, color: accent + '05' }]) } }]
      });
      return;
    }
    if (weeklyMode === 'majors') {
      sub.textContent = 'Installs of Mycodo 8 (and older) and of Mycodo 9 each week. A computer that runs both counts in each';
      const mw = data.major_weeks;
      const lines = [css('--bar-1'), css('--bar-4')];
      const start = Math.max(0, 100 - 100 * 156 / Math.max(mw.weeks.length, 1));
      chart('chart-weekly', {
        grid: { left: 8, right: 36, top: 40, bottom: 50, containLabel: true },
        legend: { top: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 10, textStyle: { color: css('--muted') } },
        tooltip: { trigger: 'axis', valueFormatter: v => fmt(v) + ' installs' },
        xAxis: { type: 'category', data: mw.weeks, boundaryGap: false },
        yAxis: { type: 'value', minInterval: 1, splitLine: { lineStyle: { color: css('--border') } } },
        dataZoom: [{ type: 'inside', start }, { type: 'slider', height: 22, bottom: 8, start }],
        series: mw.series.map(([name, values], i) => ({ name, type: 'line', showSymbol: mw.weeks.length < 3,
          data: values, lineStyle: { width: 2, color: lines[i] }, itemStyle: { color: lines[i] } }))
      });
      return;
    }
    // By version: the newest versions get their own band, newest highlighted
    sub.textContent = 'Installs per Mycodo version (major.minor) each week, newest highlighted';
    const vw = data.version_weeks;
    const named = vw.series.filter(s => s[0] !== 'Older').map(s => s[0]);
    // Oldest to newest, the same scales as the map: purple to yellow on dark,
    // pale yellow to dark red on light. A thin line in the card colour separates bands.
    const ramp = isDark()
      ? ['#5b3a8e', '#4a4c9e', '#3e5ea8', '#2a83a8', '#25a28c', '#57bf68', '#a6d64a', '#f6e443']
      : ['#fde9a9', '#f9c66a', '#f29d4b', '#e8854a', '#e0713f', '#c24a3c', '#9a2d3d', '#68183a'];
    const colors = named.length === 1 ? [css('--accent')] : ramp.slice(ramp.length - named.length);
    const older = isDark() ? '#59606c' : '#c3c9d2';
    const series = vw.series.map(([name, values]) => ({
      name, type: 'line', stack: 'versions', showSymbol: false,
      lineStyle: { width: 1, color: css('--panel') },
      areaStyle: { opacity: 1 }, emphasis: { focus: 'series' },
      itemStyle: { color: name === 'Older' ? older : colors[named.indexOf(name)] }, data: values
    }));
    // Show the last three years first; the slider reaches back to the start
    const start = Math.max(0, 100 - 100 * 156 / Math.max(vw.weeks.length, 1));
    chart('chart-weekly', {
      grid: { left: 8, right: 36, top: 40, bottom: 50, containLabel: true },
      legend: { top: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 10, textStyle: { color: css('--muted') },
        data: vw.series.map(s => s[0]).reverse() },
      tooltip: { trigger: 'axis', order: 'seriesDesc' },
      xAxis: { type: 'category', data: vw.weeks, boundaryGap: false },
      yAxis: { type: 'value', splitLine: { lineStyle: { color: css('--border') } } },
      dataZoom: [{ type: 'inside', start }, { type: 'slider', height: 22, bottom: 8, start }],
      series
    });
  }

  function featuresChart() {
    const f = data.features.slice().reverse();
    chart('chart-features', {
      grid: { left: 8, right: 96, top: 6, bottom: 6, containLabel: true },
      xAxis: { type: 'value', max: 100, show: false },
      yAxis: { type: 'category', data: f.map(x => x.name), axisTick: { show: false }, axisLine: { show: false },
        axisLabel: { color: css('--text') } },
      tooltip: { trigger: 'item', formatter: p => { const x = f[p.dataIndex];
        return `${x.name}: ${x.share}% of installs (${fmt(x.installs)})<br>Median ${x.median} when used` +
          (x.active != null ? `<br>${fmt(x.active)} installs with at least one active` : ''); } },
      series: [{ type: 'bar', data: f.map(x => x.share), barMaxWidth: 18,
        itemStyle: { color: css('--bar-4'), borderRadius: [0, 3, 3, 0] },
        label: { show: true, position: 'right', color: css('--muted'), formatter: p => `${p.value}% · ${fmt(f[p.dataIndex].installs)}` } }]
    });
  }

  async function mapChart() {
    const el = document.getElementById('chart-map');
    if (!el) return;
    if (!mapReady) mapReady = fetch(el.dataset.geojson).then(r => r.json()).then(geo => echarts.registerMap('countries', geo));
    await mapReady;
    const names = Object.fromEntries(data.countries.map(c => [c[0], c[1]]));
    chart('chart-map', {
      tooltip: { trigger: 'item', formatter: p => `${names[p.name] || p.data && p.data.label || p.name}${p.value ? ': ' + fmt(p.value) + ' installs' : ''}` },
      visualMap: { type: 'piecewise', left: 4, bottom: 4, itemWidth: 12, itemHeight: 10, textStyle: { color: css('--muted'), fontSize: 11 },
        pieces: [{ min: 100, label: '100+' }, { min: 50, max: 99, label: '50–99' }, { min: 20, max: 49, label: '20–49' },
          { min: 10, max: 19, label: '10–19' }, { min: 5, max: 9, label: '5–9' }, { min: 2, max: 4, label: '2–4' }, { min: 1, max: 1, label: '1' }],
        inRange: { color: isDark() ? ['#5b3a8e', '#3e5ea8', '#2a83a8', '#25a28c', '#57bf68', '#a6d64a', '#f6e443']
                                   : ['#fde9a9', '#f9c66a', '#f29d4b', '#e0713f', '#c24a3c', '#9a2d3d', '#68183a'] } },
      series: [{ type: 'map', map: 'countries', nameProperty: 'code', roam: true, scaleLimit: { min: 1, max: 8 },
        data: data.countries.map(c => ({ name: c[0], value: c[2] })),
        itemStyle: { areaColor: isDark() ? '#262d39' : '#eceff3', borderColor: isDark() ? '#3a4352' : '#ffffff', borderWidth: 0.5 },
        emphasis: { label: { show: false }, itemStyle: { areaColor: isDark() ? '#ffffff' : '#2f6fde' } } }]
    });
  }

  function configChart() {
    chart('chart-config', {
      grid: { left: 8, right: 12, top: 34, bottom: 40, containLabel: true },
      legend: { top: 0, icon: 'roundRect', itemWidth: 12, itemHeight: 10, textStyle: { color: css('--muted') } },
      tooltip: { trigger: 'axis' },
      xAxis: { type: 'time' },
      yAxis: { type: 'value', minInterval: 1, splitLine: { lineStyle: { color: css('--border') } } },
      dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 6 }],
      series: data.series.map(([name, points]) => ({ name, type: 'line', step: 'end', showSymbol: false, data: points }))
    });
  }

  function draw() {
    if (!data) return;
    charts.forEach(c => c.dispose());
    charts = [];
    const page = document.body.dataset.page;
    if (page === 'overview') {
      weeklyChart();
      barChart('chart-versions', data.versions, data.installs, css('--bar-1'));
      barChart('chart-os', data.os, data.installs, css('--bar-2'));
      barChart('chart-models', data.models, data.installs, css('--bar-3'));
      mapChart();
    } else if (page === 'mycodo8' || page === 'mycodo9') {
      if (!document.getElementById('chart-weekly')) return;
      weeklyMode = 'versions';
      weeklyChart();
      barChart('chart-versions', data.versions, data.installs, css('--bar-1'));
      barChart('chart-os', data.os, data.installs, css('--bar-2'));
      barChart('chart-models', data.models, data.installs, css('--bar-3'));
      barChart('chart-outputs', data.outputs, data.installs, css('--bar-4'));
      featuresChart();
      const d = data.details;
      if (d && d.installs) {
        barChart('chart-arch', d.architectures, d.installs, css('--bar-1'));
        barChart('chart-python', d.pythons, d.installs, css('--bar-2'));
        barChart('chart-install-type', d.install_types, d.installs, css('--bar-3'));
      }
    } else if (page === 'install') {
      configChart();
    }
  }

  const modes = document.getElementById('weekly-mode');
  if (modes) modes.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b) return;
    weeklyMode = b.dataset.mode;
    modes.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
    const old = charts.find(c => c.getDom().id === 'chart-weekly');
    if (old) { old.dispose(); charts = charts.filter(c => c !== old); }
    weeklyChart();
  });

  draw();
})();
