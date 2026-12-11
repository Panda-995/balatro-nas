(() => {
  'use strict';

  const api = '/api/save';
  const journalKey = 'balatro-nas:pending';
  const requestTimeout = 15_000;

  async function start(boot) {
    const panel = document.createElement('div');
    Object.assign(panel.style, {
      position: 'fixed', left: '8px', bottom: 'max(8px, env(safe-area-inset-bottom))',
      zIndex: '50', maxWidth: 'min(370px, calc(100vw - 16px))', padding: '5px 9px',
      borderRadius: '6px', background: '#142028', color: '#fff', font: '13px/1.5 system-ui',
    });
    const status = document.createElement('span');
    status.setAttribute('role', 'status');
    const openNas = document.createElement('button');
    openNas.type = 'button';
    openNas.textContent = '载入 NAS 存档';
    openNas.style.minHeight = '44px';
    openNas.hidden = true;
    panel.append(status, openNas);
    document.body.append(panel);

    function show(message) {
      if (status.textContent !== message) status.textContent = message;
    }

    let journalText;
    let journal;
    try {
      journalText = localStorage.getItem(journalKey);
      const entry = JSON.parse(journalText);
      if (entry && typeof entry.latest === 'string' && typeof entry.attempt === 'string' &&
          /^"[a-f\d]{64}"$/.test(entry.base)) {
        journal = entry;
      }
    } catch {
      // NAS storage also works when browser storage is disabled.
    }

    function clearJournal() {
      try {
        if (localStorage.getItem(journalKey) === journalText) localStorage.removeItem(journalKey);
      } catch {
        // Browser recovery is optional after a confirmed NAS write.
      }
    }

    show('正在读取 NAS 存档…');
    let revision;
    let remote;
    try {
      const response = await fetch(api, {cache: 'no-store', signal: AbortSignal.timeout(requestTimeout)});
      revision = response.headers.get('ETag');
      if (!response.ok || !revision) throw new Error(`HTTP ${response.status}`);
      remote = JSON.stringify(await response.json());
    } catch (error) {
      console.error('Cannot read NAS save', error);
      show('读取 NAS 存档失败，请检查服务后刷新。');
      const loading = document.getElementById('loading');
      if (loading) loading.textContent = status.textContent;
      return;
    }

    const files = new Map(Object.entries(JSON.parse(journal?.latest ?? remote)));
    let confirmed = remote;
    let attempt = null;
    let running = false;
    let queued = false;
    let blocked = false;
    let retry = null;

    const snapshot = () => JSON.stringify(Object.fromEntries(files));

    function stopSaving(message) {
      blocked = true;
      show(message);
      openNas.hidden = false;
    }

    openNas.addEventListener('click', () => {
      clearJournal();
      location.reload();
    });

    function record() {
      const latest = snapshot();
      try {
        const entry = JSON.stringify({base: revision, attempt: attempt ?? latest, latest});
        localStorage.setItem(journalKey, entry);
        journalText = entry;
      } catch {
        // A failed browser recovery write does not prevent a NAS write.
      }
    }

    async function flush() {
      if (running || blocked || retry !== null) return;
      const latest = snapshot();
      if (attempt === null && latest === confirmed) {
        clearJournal();
        return;
      }

      running = true;
      attempt ??= latest;
      record();
      show('尚未收到 NAS 保存确认…');
      const body = attempt;
      try {
        const response = await fetch(api, {
          method: 'PUT', headers: {'Content-Type': 'application/json', 'If-Match': revision},
          body, keepalive: new Blob([body]).size <= 64 * 1024,
          signal: AbortSignal.timeout(requestTimeout),
        });
        if (response.status === 412) {
          stopSaving('NAS 存档已被另一页面更新。请先导出本页进度，再载入 NAS 存档。');
          return;
        }
        if (response.status === 413) {
          stopSaving('存档超过 8 MiB。请先导出本页进度。');
          return;
        }
        const nextRevision = response.headers.get('ETag');
        if (!response.ok || !nextRevision) throw new Error(`HTTP ${response.status}`);
        revision = nextRevision;
        confirmed = body;
        attempt = null;
        if (snapshot() === confirmed) {
          clearJournal();
          show('NAS 已保存');
        } else {
          record();
          queueMicrotask(flush);
        }
      } catch (error) {
        console.error('Cannot write NAS save', error);
        show('NAS 保存失败，正在重试。可以先导出本页进度。');
        retry = setTimeout(() => {
          retry = null;
          flush();
        }, 3000);
      } finally {
        running = false;
      }
    }

    function changed() {
      // Batch one game update or one import into a single snapshot.
      if (queued || blocked) return;
      queued = true;
      queueMicrotask(() => {
        queued = false;
        if (blocked) return;
        if (running || retry !== null) record();
        else flush();
      });
    }

    if (journal && journal.latest !== remote) {
      if (journal.base === revision) {
        attempt = journal.attempt;
      } else if (journal.attempt !== remote) {
        stopSaving('本页有未同步的进度。请先导出，再载入 NAS 存档。');
      }
    }
    if (!blocked) {
      show(confirmed === '{}' ? 'NAS 存档已连接' : '已载入 NAS 存档');
      changed();
    }
    window.__atbStore = {
      persistent: true,
      map: files,
      get: (key) => files.get(key),
      set(key, value) {
        if (files.get(key) === value) return;
        files.set(key, value);
        changed();
      },
      remove(key) {
        if (files.delete(key)) changed();
      },
    };
    const originalBoot = window.ATB.Runtime.prototype.boot;
    window.ATB.Runtime.prototype.boot = function () {
      originalBoot.call(this);
      // Submit the game's existing checkpoints without its 30-second write delay.
      this.host.run('G.F_SAVE_TIMER = 0', 'nas-save-timer');
    };
    boot();
  }

  window.BalatroNasSave = {start};
})();
