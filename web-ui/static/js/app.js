/**
 * AIO Analytics Builder — Shared UI utilities
 */

// Themes: light (base styles), dark (body.dark-theme), Brad's (body.brad-theme, theme-brad.css on top of light)
const THEMES = {light: '☀️', dark: '🌙', brad: '☕'};

function currentTheme() {
    const b = document.body.classList;
    return b.contains('brad-theme') ? 'brad' : b.contains('dark-theme') ? 'dark' : 'light';
}

function setTheme(name) {
    if (!THEMES[name]) name = 'light';
    document.body.classList.toggle('dark-theme', name === 'dark');
    document.body.classList.toggle('brad-theme', name === 'brad');
    localStorage.setItem('aio-theme', name);
    syncThemeButton();
    closeThemeMenu();
}

function syncThemeButton() {
    const cur = currentTheme(), icon = document.getElementById('theme-current');
    if (icon) icon.textContent = THEMES[cur];
    document.querySelectorAll('#theme-menu [data-theme]').forEach(b => b.setAttribute('aria-checked', String(b.dataset.theme === cur)));
}

function toggleThemeMenu(e) {
    if (e) e.stopPropagation();
    const m = document.getElementById('theme-menu');
    if (!m) return;
    const open = m.classList.toggle('hidden') === false;
    document.getElementById('theme-btn').setAttribute('aria-expanded', String(open));
}

function closeThemeMenu() {
    const m = document.getElementById('theme-menu');
    if (m) m.classList.add('hidden');
    const b = document.getElementById('theme-btn');
    if (b) b.setAttribute('aria-expanded', 'false');
}

// Kept for older callers: steps light → dark → Brad's
function toggleTheme() {
    const order = ['light', 'dark', 'brad'];
    setTheme(order[(order.indexOf(currentTheme()) + 1) % order.length]);
}

document.addEventListener('click', e => { if (!e.target.closest('#theme-menu')) closeThemeMenu(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeThemeMenu(); });
document.addEventListener('DOMContentLoaded', syncThemeButton);

function showResult(elementId, ok, message) {
    const el = document.getElementById(elementId);
    if (!el) return;
    el.textContent = message;
    el.className = 'test-result ' + (ok === null ? 'loading' : ok ? 'ok' : 'err');
}

// Collapsible guide steps — only top-level title toggles
document.addEventListener('click', (e) => {
    const strong = e.target.closest('.guide-step > div > strong:first-child');
    if (strong) {
        const step = strong.closest('.guide-step');
        if (step) step.classList.toggle('collapsed');
    }
});

// Copy button
function copyText(text, btn) {
    navigator.clipboard.writeText(text).then(() => {
        btn.classList.add('copied');
        btn.textContent = '✓';
        setTimeout(() => { btn.classList.remove('copied'); btn.textContent = '⧉'; }, 1500);
    });
}

// Check for updates on page load
document.addEventListener('DOMContentLoaded', checkVersion);

async function checkVersion() {
    try {
        const r = await fetch('/api/version');
        const j = await r.json();
        const btn = document.getElementById('update-btn');

        if (j.update_available) {
            btn.className = 'update-btn update-btn-active';
            btn.disabled = false;
            btn.title = `Update available: v${j.remote} (you have v${j.local})`;
            const versionEl = document.getElementById('brand-version');
            versionEl.textContent = `v${j.local} — update available`;
            versionEl.classList.add('version-outdated');

            // Show update banner at top of page
            const existing = document.getElementById('update-banner');
            if (!existing) {
                const banner = document.createElement('div');
                banner.id = 'update-banner';
                banner.className = 'update-banner';
                banner.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`
                    + `<span><strong>A new version of AIO is available</strong> (v${j.remote}). Click the <strong>update button</strong> in the upper left to update.</span>`
                    + `<button onclick="this.parentElement.remove()" class="update-banner-close">&times;</button>`;
                const content = document.querySelector('.content');
                if (content) content.prepend(banner);
            }
        } else {
            btn.className = 'update-btn update-btn-gray';
            btn.disabled = true;
            btn.title = `Up to date (v${j.local})`;
        }
    } catch (e) {
        // Silently fail — offline or no git
    }
}

async function waitForServer(label) {
    // Wait up to ~30s for the restarted server; say so plainly if it doesn't come back
    await new Promise(r => setTimeout(r, 2500));
    for (let i = 0; i < 14; i++) {
        try {
            const ping = await fetch('/api/version', {signal: AbortSignal.timeout(2000)});
            if (ping.ok) { location.reload(); return; }
        } catch (e) { /* still restarting */ }
        await new Promise(r => setTimeout(r, 1000));
    }
    label.textContent = 'Restart failed';
    alert("AIO didn't come back after restarting. Relaunch AIO Builder. The reason is at the end of aio_launcher.log in the AIO folder.");
}

async function restartServer() {
    const btn = document.querySelector('.restart-btn');
    const label = document.getElementById('brand-version');
    const before = label.textContent;
    btn.disabled = true;
    try {
        let j = await fetch('/api/restart', {method: 'POST'}).then(r => r.json());
        if (j.busy && j.busy.length) {
            const ok = confirm('Restarting stops what is running: ' + j.busy.join(', ') +
                               '.\n\nRestart anyway? (Cancel to wait until it finishes.)');
            if (!ok) { btn.disabled = false; return; }
            j = await fetch('/api/restart', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                             body: JSON.stringify({force: true})}).then(r => r.json());
        }
        if (!j.ok) { label.textContent = before; btn.disabled = false; return; }
    } catch (e) {
        // The request didn't get through. Either the server is already restarting, or it isn't running at
        // all (its Terminal window was closed, or AIO was relaunched): then there's nothing to restart.
        const up = await fetch('/api/version', {signal: AbortSignal.timeout(2500)}).then(r => r.ok).catch(() => false);
        if (!up) {
            label.textContent = 'AIO not running';
            btn.disabled = false;
            alert("AIO isn't running, so there's nothing to restart. Its Terminal window may have been closed. " +
                  "Open AIO Builder to start it again, then reload this page.");
            return;
        }
    }
    label.textContent = 'Restarting...';
    await waitForServer(label);
}

async function runUpdate() {
    const btn = document.getElementById('update-btn');
    btn.classList.add('spinning');
    btn.disabled = true;

    try {
        const r = await fetch('/api/update', {method: 'POST'});
        const j = await r.json();

        if (j.ok && j.updated && j.restart_deferred) {
            btn.className = 'update-btn update-success';
            btn.title = 'Updated. Restart AIO when this finishes: ' + j.restart_deferred.join(', ');
            alert('Update downloaded. Restart AIO (sidebar restart button) when this finishes: ' +
                  j.restart_deferred.join(', ') + '.');
        } else if (j.ok && j.updated) {
            btn.className = 'update-btn update-success';
            document.getElementById('brand-version').textContent = 'Restarting...';
            // Server auto-restarts via Flask reloader — wait for it, then reload
            async function waitAndReload() {
                await new Promise(r => setTimeout(r, 3000));
                for (let i = 0; i < 10; i++) {
                    try {
                        const ping = await fetch('/api/version', {signal: AbortSignal.timeout(2000)});
                        if (ping.ok) { location.reload(); return; }
                    } catch (e) { /* server still restarting */ }
                    await new Promise(r => setTimeout(r, 1000));
                }
                location.reload();
            }
            waitAndReload();
        } else if (j.ok) {
            btn.className = 'update-btn update-btn-gray';
            btn.disabled = true;
            btn.title = 'Already up to date';
        } else {
            btn.title = 'Update failed: ' + j.output;
            btn.classList.add('update-error');
            setTimeout(() => { btn.classList.remove('update-error'); btn.disabled = false; }, 3000);
        }
    } catch (e) {
        btn.title = 'Update failed: ' + e.message;
    }

    btn.classList.remove('spinning');
}

// ---- Claude AI status (Setup + Connections) ----
// Renders where AIO's Claude credentials come from, with Test / switch actions.
// `box` is the element to fill; `onManual` shows that page's paste form.
async function renderClaudeStatus(box, onManual) {
    let j;
    try { j = await (await fetch('/api/chat/status')).json(); } catch (e) { return null; }
    if (!j.available) { box.innerHTML = ''; return j; }
    const switchBack = (!j.auto && j.claude_code_available)
        ? `<button class="btn btn-ghost btn-sm" onclick="useClaudeCodeCreds(this)">Use Claude Code credentials instead</button>` : '';
    const saved = (j.source || '').startsWith('saved_');
    const other = (j.auto || saved) ? `<button class="btn btn-ghost btn-sm" data-act="manual">Use a different key</button>` : '';
    const remove = saved ? `<button class="btn btn-ghost btn-sm" onclick="removeSavedClaudeKey(this)">Remove saved key</button>` : '';
    // A direct Anthropic key often has per-minute limits below what Describe it / Rev Intel drafting ask for
    const apiNote = j.warning
        ? `<p style="font-size:12px; margin:0 0 8px; color:#C0392B"><strong>⚠ ${j.warning}</strong></p>`
        : j.kind === 'Anthropic API'
        ? `<p style="font-size:12px; margin:0 0 8px; opacity:0.85">This is a direct Anthropic API key, not the Salesforce Claude gateway. Low-tier keys pass Test but are refused on big steps (data app design, Rev Intel drafting) with a rate limit. If that happens, set up the Claude Code rollout and use its credentials.</p>`
        : '';
    box.innerHTML = `
        <div style="padding:12px 16px; background:rgba(20,184,166,0.08); border:1px solid rgba(20,184,166,0.25); border-radius:10px">
            <p style="font-size:13px; margin:0 0 8px"><strong style="color:#14B8A6">✓ Claude connected</strong> — using ${j.source_label} (${j.kind})</p>
            ${apiNote}
            <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center">
                <button class="btn btn-secondary btn-sm" onclick="testClaudeCreds(this)">Test</button>
                ${other}${remove}${switchBack}
                <span class="test-result" data-role="claude-test"></span>
            </div>
        </div>`;
    const m = box.querySelector('[data-act="manual"]');
    if (m && onManual) m.onclick = () => onManual();
    return j;
}

async function testClaudeCreds(btn) {
    const out = btn.parentElement.querySelector('[data-role="claude-test"]');
    out.textContent = 'Testing…'; out.className = 'test-result loading';
    try {
        const j = await (await fetch('/api/chat/test', {method: 'POST'})).json();
        out.textContent = j.ok ? '✓ ' + j.message : (j.message || j.error);
        out.className = 'test-result ' + (j.ok ? 'ok' : 'err');
    } catch (e) { out.textContent = e.message; out.className = 'test-result err'; }
}

async function removeSavedClaudeKey(btn) {
    if (!confirm('Remove the Claude key saved in AIO? AIO will use Claude Code\'s credentials if this Mac has them.')) return;
    btn.disabled = true;
    await fetch('/api/chat/remove-key', {method: 'POST'});
    location.reload();
}

async function useClaudeCodeCreds(btn) {
    btn.disabled = true;
    await fetch('/api/chat/use-claude-code', {method: 'POST'});
    location.reload();
}
