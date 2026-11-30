// Small helpers for the report page. Works offline; no libraries.
// 1) Highlights the current section in the sidebar and top bar while scrolling.
// 2) Adds a "Copy" button to every code block.
(function () {
  var links = Array.prototype.slice.call(document.querySelectorAll('.toc a, .topbar nav a'));
  var ids = [];
  links.forEach(function (a) {
    var id = a.getAttribute('href').slice(1);
    if (id && ids.indexOf(id) === -1 && document.getElementById(id)) ids.push(id);
  });

  function update() {
    var current = null;
    ids.forEach(function (id) {
      var el = document.getElementById(id);
      if (el.getBoundingClientRect().top < 120) current = id;
    });
    links.forEach(function (a) {
      a.classList.toggle('active', a.getAttribute('href') === '#' + current);
    });
  }
  window.addEventListener('scroll', update, { passive: true });
  update();

  document.querySelectorAll('pre').forEach(function (pre) {
    var btn = document.createElement('button');
    btn.className = 'copy-btn';
    btn.type = 'button';
    btn.textContent = 'Copy';
    btn.addEventListener('click', function () {
      var text = pre.querySelector('code') ? pre.querySelector('code').innerText : pre.innerText;
      try {
        navigator.clipboard.writeText(text).then(function () {
          btn.textContent = 'Copied';
          setTimeout(function () { btn.textContent = 'Copy'; }, 1500);
        });
      } catch (e) { /* clipboard unavailable on some file:// setups; ignore */ }
    });
    pre.appendChild(btn);
  });
})();
