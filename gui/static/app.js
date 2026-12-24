const $ = (id) => document.getElementById(id);
let state = null;
let info = null;
let previewTimer = null;
let jobTimer = null;

async function api(path, opts) {
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}

function rgbCss(c) {
  return 'rgb(' + c.map(v => Math.round(Math.max(0, Math.min(1, v)) * 255)).join(',') + ')';
}

function renderPalette(pal) {
  const row = $('paletteRow');
  if (!pal) { row.innerHTML = ''; return; }
  row.innerHTML = [
    ['主色', pal.tint], ['深色边缘', pal.tint_deep], ['高光', pal.tint_light]
  ].map(([n, c]) => `<span class="swatch"><i style="background:${rgbCss(c)}"></i>${n}</span>`).join('');
}

function applyStateUI() {
  if (!state) return;
  $('wpName').textContent = state.wallpaper_name || '-';
  $('wpPath').textContent = state.wallpaper_path || '';
  $('wpThumb').src = '/wallpaper-thumb?ts=' + Date.now();
  const extract = !!state.extract_color;
  document.querySelector('input[name=color][value=default]').checked = !extract;
  document.querySelector('input[name=color][value=extract]').checked = extract;
  const sizePct = Math.round(Number(state.size_pct || 55));
  $('sizeSlider').value = sizePct;
  $('sizeVal').textContent = sizePct + '%';
  $('soundCheck').checked = !!state.sound;
}

async function refreshState() {
  info = await api('/api/state');
  state = info.state;
  $('matugenBadge').textContent = info.matugen ? 'matugen 已安装' : 'matugen 未安装';
  $('matugenBadge').classList.toggle('off', !info.matugen);
  $('extractHint').textContent = info.matugen
    ? '用 matugen 从壁纸提取主色作为玻璃颜色'
    : '未检测到 matugen：将回退到内置取色算法（主色取自壁纸的鲜艳色）';
  $('infoScreen').textContent = `${info.screen.w}×${info.screen.h} (${info.screen.name})`;
  $('infoFrames').textContent = info.frames + ' 帧 · 进度驱动';
  $('infoTheme').textContent = info.current_theme || '-';
  $('infoPlugin').textContent = info.plugin_built ? '已编译' : '未编译（请重新运行 install.sh）';
  $('aplayHint').style.display = info.aplay ? 'none' : 'block';
  $('envline').innerHTML = `matugen: <b>${info.matugen ? '可用' : '不可用'}</b> · 屏幕: <b>${info.screen.w}×${info.screen.h}</b>` +
    (info.test_root ? ` · <b>测试根: ${info.test_root}</b>` : '') +
    (info.is_root ? ' · <b>root</b>' : '');
  applyStateUI();
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(refreshPreview, 180);
}

async function refreshPreview() {
  try {
    const pv = await api('/api/preview');
    renderPalette(pv.palette);
    $('paletteNote').textContent = `颜色来源: ${pv.palette.name}（${pv.note}）`;
    for (const img of pv.images) {
      if (img.tag === 'mid') $('prevMid').src = img.url;
      if (img.tag === 'final') $('prevFinal').src = img.url;
    }
  } catch (e) {
    $('paletteNote').textContent = '预览失败: ' + e.message;
  }
}

async function postConfig(body) {
  const r = await api('/api/config', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  });
  state = r.state;
  applyStateUI();
  schedulePreview();
}

function bind() {
  $('fileInput').addEventListener('change', async (ev) => {
    const f = ev.target.files[0];
    if (!f) return;
    try {
      $('wpName').textContent = '上传中…';
      const r = await api('/api/wallpaper?name=' + encodeURIComponent(f.name), { method: 'POST', body: f });
      state = r.state;
      applyStateUI();
      schedulePreview();
    } catch (e) {
      alert('上传失败: ' + e.message);
    }
  });
  $('btnDefault').addEventListener('click', () => postConfig({ source: 'default' }));
  $('btnPath').addEventListener('click', () => {
    const p = $('pathInput').value.trim();
    if (!p) return;
    postConfig({ source: 'path', path: p }).catch(e => alert('路径无效: ' + e.message));
  });
  document.querySelectorAll('input[name=color]').forEach(el => {
    el.addEventListener('change', () => postConfig({ extract_color: el.value === 'extract' }));
  });
  $('sizeSlider').addEventListener('input', () => {
    $('sizeVal').textContent = $('sizeSlider').value + '%';
  });
  $('sizeSlider').addEventListener('change', () => {
    postConfig({ size_pct: Number($('sizeSlider').value) });
  });
  $('soundCheck').addEventListener('change', () => {
    postConfig({ sound: $('soundCheck').checked });
  });
  $('btnDeploy').addEventListener('click', startDeploy);
}

function logAppend(text) {
  const el = $('log');
  if (el.dataset.clean !== '1') { el.textContent = ''; el.dataset.clean = '1'; }
  el.textContent += text + '\n';
  el.scrollTop = el.scrollHeight;
}

async function startDeploy() {
  const btn = $('btnDeploy');
  btn.disabled = true;
  $('log').textContent = '';
  $('log').dataset.clean = '1';
  try {
    await api('/api/deploy', { method: 'POST' });
    pollJob();
  } catch (e) {
    logAppend('错误: ' + e.message);
    btn.disabled = false;
  }
}

async function pollJob() {
  clearTimeout(jobTimer);
  try {
    const j = await api('/api/job');
    const el = $('log');
    el.textContent = j.log.join('\n') + (j.log.length ? '\n' : '');
    el.scrollTop = el.scrollHeight;
    if (j.running) {
      $('btnDeploy').disabled = true;
      $('btnDeploy').textContent = '部署中…';
      jobTimer = setTimeout(pollJob, 300);
      return;
    }
    $('btnDeploy').disabled = false;
    if (j.done && j.ok) {
      $('btnDeploy').textContent = '已部署 ✓ 重启后生效';
      setTimeout(() => { $('btnDeploy').textContent = '再次部署到 Plymouth'; }, 4000);
    } else if (j.done) {
      $('btnDeploy').textContent = '部署失败（查看日志）';
    } else {
      $('btnDeploy').textContent = '部署到 Plymouth';
    }
  } catch (e) {
    jobTimer = setTimeout(pollJob, 800);
  }
}

async function checkOngoingJob() {
  try {
    const j = await api('/api/job');
    if (j.running) { logAppend('检测到正在进行的部署任务…'); pollJob(); }
  } catch (e) { /* ignore */ }
}

(async function init() {
  bind();
  try {
    await refreshState();
    await refreshPreview();
    checkOngoingJob();
  } catch (e) {
    alert('初始化失败: ' + e.message);
  }
})();
