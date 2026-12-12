/* Peaje 402: muro para personas. Recarga con push CoDi y desbloquea el artículo. */
(function () {
  var box = document.getElementById('peaje402');
  if (!box) return;
  var rest = box.getAttribute('data-rest');
  var post = box.getAttribute('data-post');
  var status = box.querySelector('.peaje402-status');

  function say(text, kind) {
    status.textContent = text;
    status.className = 'peaje402-status' + (kind ? ' is-' + kind : '');
  }

  function call(method, path, body) {
    return fetch(rest + path, {
      method: method,
      credentials: 'same-origin',
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) {
      return r.json().then(function (data) {
        if (!r.ok) throw new Error((data && data.message) || 'Algo falló. Intenta otra vez.');
        return data;
      });
    });
  }

  function poll(id, started) {
    if (Date.now() - started > 7 * 60 * 1000) {
      say('El cobro venció sin aprobarse. Puedes intentar otra vez.', 'error');
      return;
    }
    call('GET', 'reader/topup/' + id).then(function (data) {
      if (data.status === 'PAID') {
        say('¡Listo! Desbloqueando el artículo…', 'ok');
        if (data.unlocked) { location.reload(); return; }
        call('POST', 'reader/unlock', { post_id: post }).then(function () { location.reload(); });
      } else if (data.status === 'PENDING') {
        setTimeout(function () { poll(id, started); }, 3000);
      } else {
        say('El cobro no se completó. Puedes intentar otra vez.', 'error');
      }
    }).catch(function (e) { say(e.message, 'error'); });
  }

  var form = box.querySelector('.peaje402-topup');
  if (form) {
    form.addEventListener('submit', function (ev) {
      ev.preventDefault();
      var phone = form.phone.value.replace(/\D/g, '');
      if (phone.length !== 10) { say('Escribe tu celular a 10 dígitos.', 'error'); return; }
      form.querySelector('button').disabled = true;
      say('Mandando el cobro CoDi…');
      call('POST', 'reader/topup', { phone: phone, post_id: post }).then(function (data) {
        say(data.message + ' Apruébalo en tu app bancaria; aquí esperamos.');
        poll(data.request_id, Date.now());
      }).catch(function (e) {
        form.querySelector('button').disabled = false;
        say(e.message, 'error');
      });
    });
  }

  var unlock = box.querySelector('.peaje402-unlock');
  if (unlock) {
    unlock.addEventListener('click', function () {
      unlock.disabled = true;
      call('POST', 'reader/unlock', { post_id: post }).then(function (data) {
        if (data.ok) { location.reload(); return; }
        unlock.disabled = false;
        say('Tu saldo no alcanza. Recarga para seguir leyendo.', 'error');
      }).catch(function (e) { unlock.disabled = false; say(e.message, 'error'); });
    });
  }
})();
