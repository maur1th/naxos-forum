// Paste images in message fields: they are uploaded, then shown with [img].
(function () {
  var UPLOAD_URL = '/forum/upload_image/';
  var csrf = document.querySelector('meta[name="csrf-token"]');
  if (!csrf) return;
  var count = 0;
  var queue = Promise.resolve();  // one upload at a time

  // Replace a part of the text without moving the caret or the focus.
  // execCommand is deprecated but it is the only way to keep the undo history.
  function replaceRange(el, start, end, text) {
    var active = document.activeElement;
    var added = text.length - (end - start);
    function moved(position) {
      if (position >= end) return position + added;
      return Math.min(position, start + text.length);
    }
    var selectionStart = moved(el.selectionStart);
    var selectionEnd = moved(el.selectionEnd);
    el.focus({preventScroll: true});
    el.setSelectionRange(start, end);
    if (!document.execCommand(text ? 'insertText' : 'delete', false, text)) {
      el.setRangeText(text);
    }
    el.setSelectionRange(selectionStart, selectionEnd);
    if (active && active !== el) active.focus({preventScroll: true});
  }

  function upload(file) {
    var body = new FormData();
    body.append('image', file);
    return fetch(UPLOAD_URL, {
      method: 'POST',
      headers: {'X-CSRFToken': csrf.content},
      credentials: 'same-origin',
      body: body
    }).then(function (response) {
      if (response.status === 413) {
        throw new Error('Image trop volumineuse (10 Mo maximum).');
      }
      if (response.redirected || response.status === 403) {
        throw new Error('Vous êtes déconnecté : reconnectez-vous dans un autre onglet.');
      }
      return response.json().catch(function () { return {}; });
    }, function () { return {}; }).then(function (data) {
      if (!data.url) throw new Error(data.error || "L'image n'a pas pu être envoyée.");
      return data.url;
    });
  }

  // The form can't be sent while images are missing from the text
  function addPending(form, change) {
    var pending = ($(form).data('pending-images') || 0) + change;
    $(form).data('pending-images', pending)
      .find('[type=submit]').prop('disabled', pending > 0);
  }

  function pasteImage(el, file) {
    var marker = "[Envoi de l'image " + (++count) + '…]';
    var start = el.selectionStart;
    replaceRange(el, start, el.selectionEnd, marker);
    el.setSelectionRange(start + marker.length, start + marker.length);

    function replaceMarker(text) {
      var index = el.value.indexOf(marker);
      // The member may have deleted it meanwhile
      if (index !== -1) replaceRange(el, index, index + marker.length, text);
    }
    addPending(el.form, 1);
    queue = queue.then(function () {
      return upload(file);
    }).then(function (url) {
      replaceMarker('[img]' + url + '[/img]');
    }).catch(function (error) {
      replaceMarker('');
      $('<p class="text-danger paste-image-error" role="alert">')
        .text(error.message).insertAfter(el);
    }).then(function () {
      addPending(el.form, -1);
    });
  }

  $(document).on('paste', 'textarea[name$="content_plain"]', function (event) {
    var clipboard = event.originalEvent.clipboardData;
    if (!clipboard) return;
    var images = Array.from(clipboard.files).filter(function (file) {
      return file.type.indexOf('image/') === 0;
    });
    // Word and Excel add a picture of the copied text: paste the text
    var isRichText = clipboard.types.indexOf('text/html') !== -1
      && clipboard.getData('text/plain').trim();
    if (!images.length || isRichText) return;
    event.preventDefault();
    $(this).siblings('.paste-image-error').remove();
    images.forEach(pasteImage.bind(null, this));
  });
})();
