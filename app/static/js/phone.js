// The phone upload page (templates/phone.html). A camera input holds one
// photo and forgets it when used again, so every pick is added to one list
// here: a two-page letter is two taps of "Take a photo". The list is what's
// sent, through the "Choose photos" input. The limits are checked before a
// slow upload; the server checks them again.
(function () {
  var form = document.getElementById('phone-form');
  var camera = document.getElementById('phone-camera');
  var picker = document.getElementById('phone-files');
  var list = document.getElementById('phone-list');
  var error = document.getElementById('phone-error');
  var send = document.getElementById('phone-send');
  var limits = form.dataset;
  var pages = [];

  camera.removeAttribute('name');  // its photo goes with the others

  function problem() {
    var total = pages.reduce(function (sum, f) { return sum + f.size; }, 0);
    if (pages.length > Number(limits.maxFiles)) return limits.tooMany;
    if (total > Number(limits.maxTotalBytes)) return limits.tooBig;
    if (pages.some(function (f) { return f.size > Number(limits.maxFileBytes); })) return limits.tooBig;
    return '';
  }

  function say(message) {
    error.textContent = message;
    error.hidden = !message;
  }

  function show() {
    var transfer = new DataTransfer();
    list.textContent = '';
    pages.forEach(function (file, i) {
      transfer.items.add(file);
      var row = document.createElement('li');
      var name = document.createElement('span');
      name.textContent = (i + 1) + '. ' + file.name;
      var remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'btn btn-quiet';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', 'Remove ' + file.name);
      remove.addEventListener('click', function () {
        pages.splice(i, 1);
        show();
      });
      row.append(name, remove);
      list.append(row);
    });
    picker.files = transfer.files;
    list.hidden = !pages.length;
    say(problem());
  }

  function add(event) {
    pages = pages.concat(Array.from(event.target.files));
    camera.value = '';
    show();
  }
  camera.addEventListener('change', add);
  picker.addEventListener('change', add);

  form.addEventListener('submit', function (event) {
    var message = pages.length ? problem() : limits.empty;
    if (message) {
      event.preventDefault();
      say(message);
      return;
    }
    send.disabled = true;
    send.textContent = 'Sending…';
  });
  // Back from the next page: the browser may bring this one back as it was.
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) location.reload();
  });
})();
