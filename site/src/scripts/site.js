// 键灵 Keyling 官网共用脚本：主题切换、代码复制、文档导航与本页目录。
// 页面不靠它也能读：没有脚本时主题跟随系统，目录与导航直接展开。
(function () {
  'use strict';
  var d = document, root = d.documentElement;
  // 界面文字随页面语言（Base.astro 把当前语言的文字表写进 #i18n-client）
  var STR = { copied: '已复制', copyFailed: '复制失败，请手动选中' };
  try { var j = JSON.parse(d.getElementById('i18n-client').textContent); if (j && j.copied) STR = j; } catch (e) { /* 读不到就用中文 */ }

  // ---------------------------------------------------------- 主题
  // 两态开关：不存值 = 跟随系统；与系统不同才存 light / dark（存在 <meta name="color-scheme"> 上，CSS 跟着它走）
  var meta = d.querySelector('meta[name="color-scheme"]');
  var sysDark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : { matches: false };
  var KEY = 'color-scheme';

  function stored() {
    try { var v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : null; } catch (e) { return null; }
  }
  function applyTheme(v) { if (meta) meta.content = v || 'light dark'; }

  var toggle = d.querySelector('.theme-toggle');
  if (toggle && meta && window.CSS && CSS.supports && CSS.supports('color', 'light-dark(#000, #fff)') && CSS.supports('selector(:has(a))')) {
    toggle.hidden = false;
    toggle.addEventListener('click', function () {
      var sys = sysDark.matches ? 'dark' : 'light';
      var shown = meta.content === 'light' || meta.content === 'dark' ? meta.content : sys;
      var target = shown === 'dark' ? 'light' : 'dark';
      var keep = target === sys ? null : target;   // 回到与系统一致就不再存，继续跟随系统
      try { if (keep) localStorage.setItem(KEY, keep); else localStorage.removeItem(KEY); } catch (e) { /* 存不了也照样切 */ }
      applyTheme(keep);
    });
    window.addEventListener('storage', function (e) {
      if (e.key === KEY || e.key === null) applyTheme(stored());
    });
  }

  // ---------------------------------------------------------- 复制代码
  var timers = new WeakMap();
  var lastMessage = '';

  function legacyCopy(text) {
    var prev = d.activeElement;
    var field = d.createElement('textarea');
    field.value = text;
    field.setAttribute('readonly', '');
    field.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
    d.body.appendChild(field);
    field.select();
    try { return d.execCommand('copy'); } catch (e) { return false; } finally {
      field.remove();
      if (prev && prev.focus) prev.focus({ preventScroll: true });
    }
  }

  function report(button, ok) {
    var tip = button.nextElementSibling;
    clearTimeout(timers.get(button));
    button.removeAttribute('data-copied');
    button.removeAttribute('data-failed');
    var message = ok ? STR.copied : STR.copyFailed;
    if (message === lastMessage) message += ' ';   // 同一句连说两次，读屏会跳过
    lastMessage = message;
    if (tip) tip.textContent = '';
    void button.offsetWidth;
    button.setAttribute(ok ? 'data-copied' : 'data-failed', '');
    requestAnimationFrame(function () { if (tip) tip.textContent = message; });
    timers.set(button, setTimeout(function () {
      button.removeAttribute('data-copied');
      button.removeAttribute('data-failed');
      if (tip) tip.textContent = '';
    }, 2000));
  }

  function copy(button, target) {
    var text = (target.innerText || target.textContent || '').replace(/ /g, ' ').trim();
    if (!text) return;
    var done = function (ok) { report(button, ok); };
    // 非安全上下文没有 navigator.clipboard，写入被拒时也退回老办法
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(legacyCopy(text)); });
    } else {
      done(legacyCopy(text));
    }
  }

  if ('CommandEvent' in window) {
    // command 事件不冒泡，在捕获阶段听
    d.addEventListener('command', function (e) {
      if (e.command === '--copy' && e.source) copy(e.source, e.target);
    }, true);
  } else {
    d.addEventListener('click', function (e) {
      if (e.defaultPrevented) return;
      var button = e.target.closest ? e.target.closest('button[command="--copy"]') : null;
      if (!button) return;
      var target = d.getElementById(button.getAttribute('commandfor'));
      if (target) copy(button, target);
    });
  }

  // ---------------------------------------------------------- 复制给 AI（文档页）
  // 复制的是本页的 Markdown 版（与「查看 Markdown」同一份）。鼠标移上去就先取回来，点的时候直接写剪贴板；
  // 还没取到时用 ClipboardItem 接一个 Promise（Safari 要求在点击里同步调用剪贴板）。
  var aiBtn = d.querySelector('.ai-copy');
  if (aiBtn) {
    var aiSrc = aiBtn.getAttribute('data-src');
    var aiLabel = aiBtn.querySelector('.ai-label');
    var aiText0 = aiLabel ? aiLabel.textContent : '';
    var aiStatus = aiBtn.parentNode.querySelector('[role="status"]');
    var mdText = null, mdLoad = null, aiTimer = 0;
    var loadMd = function () {
      if (!mdLoad) {
        mdLoad = fetch(aiSrc, { headers: { Accept: 'text/markdown, text/plain' } })
          .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
          .then(function (t) { mdText = t; return t; }, function (e) { mdLoad = null; throw e; });
      }
      return mdLoad;
    };
    var warm = function () { loadMd().catch(function () { /* 点的时候再试 */ }); };
    ['pointerenter', 'focus', 'touchstart'].forEach(function (ev) { aiBtn.addEventListener(ev, warm, { passive: true }); });

    // 粗估 token：汉字约一字一个，其余约四个字符一个
    var tokens = function (t) {
      var cjk = (t.match(/[\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF]/g) || []).length;
      var n = Math.round(cjk + (t.length - cjk) / 4);
      return n >= 1000 ? (Math.round(n / 100) / 10) + 'k' : String(n);
    };
    var aiReport = function (text) {
      var ok = text != null;
      clearTimeout(aiTimer);
      aiBtn.removeAttribute(ok ? 'data-failed' : 'data-copied');
      aiBtn.setAttribute(ok ? 'data-copied' : 'data-failed', '');
      var msg = ok ? (STR.aiCopied || STR.copied).replace('{n}', tokens(text)) : (STR.aiFailed || STR.copyFailed);
      if (aiLabel) aiLabel.textContent = msg;
      if (aiStatus) { aiStatus.textContent = ''; requestAnimationFrame(function () { aiStatus.textContent = msg; }); }
      aiTimer = setTimeout(function () {
        aiBtn.removeAttribute('data-copied');
        aiBtn.removeAttribute('data-failed');
        if (aiLabel) aiLabel.textContent = aiText0;
        if (aiStatus) aiStatus.textContent = '';
      }, ok ? 2500 : 4000);
    };
    var writeText = function (t) {
      var fallback = function () { aiReport(legacyCopy(t) ? t : null); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(function () { aiReport(t); }, fallback);
      else fallback();
    };
    aiBtn.addEventListener('click', function () {
      if (mdText != null) { writeText(mdText); return; }
      if (navigator.clipboard && navigator.clipboard.write && window.ClipboardItem) {
        var p = loadMd();
        var blob = p.then(function (t) { return new Blob([t], { type: 'text/plain' }); });
        navigator.clipboard.write([new ClipboardItem({ 'text/plain': blob })]).then(
          function () { p.then(aiReport); },
          function () { p.then(writeText, function () { aiReport(null); }); });
        return;
      }
      loadMd().then(writeText, function () { aiReport(null); });
    });
  }

  // 下拉菜单：原生 popover 在顶层，按按钮的位置摆到它下面、右边对齐；不支持 popover 的浏览器就地展开
  var aiMenu = d.getElementById('ai-menu');
  var aiMore = d.querySelector('.ai-more');
  if (aiMenu && aiMore) {
    var group = aiMore.parentNode;
    if ('popover' in HTMLElement.prototype) {
      var place = function () {
        var r = group.getBoundingClientRect();
        var w = aiMenu.offsetWidth, sx = window.scrollX, vw = root.clientWidth;
        aiMenu.style.top = (r.bottom + window.scrollY + 6) + 'px';
        aiMenu.style.left = (Math.max(8, Math.min(r.right - w, vw - w - 8)) + sx) + 'px';
      };
      aiMenu.addEventListener('toggle', function (e) {
        aiMore.setAttribute('aria-expanded', e.newState === 'open' ? 'true' : 'false');
        if (e.newState === 'open') place();
      });
      window.addEventListener('resize', function () { if (aiMenu.matches(':popover-open')) place(); });
      aiMenu.addEventListener('click', function (e) { if (e.target.closest && e.target.closest('a')) aiMenu.hidePopover(); });
    } else {
      aiMore.setAttribute('aria-expanded', 'false');
      var setMenu = function (open) { aiMenu.classList.toggle('open', open); aiMore.setAttribute('aria-expanded', open ? 'true' : 'false'); };
      aiMore.addEventListener('click', function () { setMenu(!aiMenu.classList.contains('open')); });
      d.addEventListener('keydown', function (e) { if (e.key === 'Escape' && aiMenu.classList.contains('open')) { setMenu(false); aiMore.focus(); } });
      d.addEventListener('click', function (e) { if (aiMenu.classList.contains('open') && !group.contains(e.target)) setMenu(false); });
    }
  }

  // ---------------------------------------------------------- 可横向滚动的区域：真的溢出时才进 Tab 顺序
  var scrollers = d.querySelectorAll('.scroll-x');
  function syncScrollers() {
    scrollers.forEach(function (el) {
      if (el.scrollWidth > el.clientWidth + 1) el.setAttribute('tabindex', '0'); else el.removeAttribute('tabindex');
    });
  }
  if (scrollers.length) {
    syncScrollers();
    if ('ResizeObserver' in window) {
      var ro = new ResizeObserver(syncScrollers);
      scrollers.forEach(function (el) { ro.observe(el); });
    } else {
      window.addEventListener('resize', syncScrollers);
    }
  }

  // ---------------------------------------------------------- 文档导航（窄屏的弹出层）
  var navBtn = d.querySelector('.docs-menu-btn');
  var nav = d.getElementById('docs-nav');
  if (navBtn && nav) {
    var narrow = window.matchMedia('(max-width: 899.98px)');
    var native = 'popover' in HTMLElement.prototype;
    if (native) {
      nav.addEventListener('toggle', function (e) { navBtn.setAttribute('aria-expanded', e.newState === 'open' ? 'true' : 'false'); });
      // 拉宽到侧栏布局时把开着的弹出层收起来
      var closeWide = function () { if (!narrow.matches && nav.matches(':popover-open')) nav.hidePopover(); };
      if (narrow.addEventListener) narrow.addEventListener('change', closeWide);
    } else {
      // 不支持 popover 的浏览器：就地展开收起
      navBtn.setAttribute('aria-expanded', 'false');
      var setOpen = function (open) {
        nav.classList.toggle('open', open);
        navBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      };
      navBtn.addEventListener('click', function () { setOpen(!nav.classList.contains('open')); });
      d.addEventListener('keydown', function (e) { if (e.key === 'Escape' && nav.classList.contains('open')) { setOpen(false); navBtn.focus(); } });
      d.addEventListener('click', function (e) {
        if (nav.classList.contains('open') && !nav.contains(e.target) && !navBtn.contains(e.target)) setOpen(false);
      });
    }
    var current = nav.querySelector('[aria-current="page"]');
    if (current && current.scrollIntoView && !narrow.matches) current.scrollIntoView({ block: 'nearest' });
  }

  // ---------------------------------------------------------- 本页目录
  var toc = d.querySelector('.toc');
  if (toc) {
    var tocBtn = toc.querySelector('.toc-toggle');
    var links = Array.prototype.slice.call(toc.querySelectorAll('a[href^="#"]'));
    var wide = window.matchMedia('(min-width: 1200px)');
    var syncToc = function () {
      // 宽屏目录常开，按钮只当标题用
      tocBtn.disabled = wide.matches;
      if (wide.matches) tocBtn.setAttribute('aria-expanded', 'true');
      else if (!tocBtn.dataset.touched) tocBtn.setAttribute('aria-expanded', 'false');
    };
    tocBtn.addEventListener('click', function () {
      tocBtn.dataset.touched = '1';
      tocBtn.setAttribute('aria-expanded', tocBtn.getAttribute('aria-expanded') === 'true' ? 'false' : 'true');
    });
    toc.addEventListener('click', function (e) {
      if (!wide.matches && e.target.closest && e.target.closest('a')) tocBtn.setAttribute('aria-expanded', 'false');
    });
    syncToc();
    if (wide.addEventListener) wide.addEventListener('change', syncToc);

    // 滚到哪一节，目录里就标哪一节
    var heads = links.map(function (a) {
      try { return d.getElementById(decodeURIComponent(a.getAttribute('href').slice(1))); } catch (e) { return null; }
    });
    var setCurrent = function (active) {
      links.forEach(function (a) {
        if (a === active) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
      });
    };
    if (window.CSS && CSS.supports && CSS.supports('scroll-target-group: auto')) {
      // :target-current 在 scrollend 之后的一帧才更新，晚两帧再读
      var syncAria = function () {
        requestAnimationFrame(function () {
          requestAnimationFrame(function () { setCurrent(toc.querySelector('a:target-current')); });
        });
      };
      syncAria();
      d.addEventListener('scrollend', syncAria);
    } else {
      var ticking = false;
      var spy = function () {
        ticking = false;
        var offset = (parseFloat(getComputedStyle(root).scrollPaddingTop) || 80) + 8;
        var active = null;
        for (var i = 0; i < heads.length; i++) {
          if (heads[i] && heads[i].getBoundingClientRect().top <= offset) active = links[i];
        }
        links.forEach(function (a) { a.classList.toggle('target-current', a === active); });
        setCurrent(active);
      };
      window.addEventListener('scroll', function () { if (!ticking) { ticking = true; requestAnimationFrame(spy); } }, { passive: true });
      spy();
    }
  }
})();
