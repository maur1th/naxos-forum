// Post editor: formatting toolbar, color picker and smileys.
// Loaded by smileys.html, once the toolbar and the text field are in the page.
(function () {
  var $text = $("textarea[id$='content_plain']");

  // Replace the selection, then move the caret and scroll to it.
  // execCommand is deprecated but it is the only way to keep the undo history.
  function replaceSelection(text, caret) {
    var el = $text[0];
    el.focus();
    if (!document.execCommand('insertText', false, text)) {
      el.setRangeText(text);
    }
    el.setSelectionRange(caret, caret);
    // Focusing again scrolls to the caret
    el.blur();
    el.focus();
  }

  // Put tags around the selection. The caret goes between the tags if nothing
  // was selected, else after them, unless its offset is given.
  function wrapSelection(openTag, closeTag, caretOffset) {
    var start = $text[0].selectionStart;
    var selected = $text.val().substring(start, $text[0].selectionEnd);
    var wrapped = openTag + selected + closeTag;
    if (caretOffset === undefined) {
      caretOffset = selected ? wrapped.length : openTag.length;
    }
    replaceSelection(wrapped, start + caretOffset);
  }

  // Toolbar: the tags are in the data attributes of the buttons
  $('#toolbar [data-open-tag]').click(function () {
    var openTag = $(this).attr('data-open-tag');
    var closeTag = $(this).attr('data-close-tag');
    // [url=]: leave the caret after the equal sign
    var needsValue = openTag.slice(-2) === '=]';
    wrapSelection(openTag, closeTag, needsValue ? openTag.length - 1 : undefined);
  });

  // Color picker
  var color;
  $('#colorpicker').colorpicker().on('changeColor', function (ev) {
    color = ev.color.toHex();
    $('#colorpicker-apply').prop('disabled', false);
  });
  $('#colorpicker-apply').click(function () {
    wrapSelection('[color=' + color + ']', '[/color]');
  });

  // Smiley panels
  var $main = $('#main');
  var $panel = $('#smileys-panel');
  var $allPanel = $('#all-smileys-panel').hide();

  function togglePanel(shown) {
    $('#show-smileys').toggleClass('active', shown);
    $main.toggleClass('col-sm-7', shown);
    $panel.toggle(shown);
  }

  // Quick replies have no #main column: the panel is below, at full width
  if (!$main.length) {
    $panel.removeClass('col-sm-5').find('br').remove();
  }
  togglePanel($panel.is('[data-shown]'));

  // On phones the panels go between the toolbar and the text field, instead of
  // below the form. Same breakpoint as Bootstrap's xs.
  var phone = window.matchMedia('(max-width: 767px)');
  var $home = $('<span hidden></span>').insertBefore($panel);
  function placePanels() {
    $panel.add($allPanel).insertAfter(phone.matches ? '#upload-image-input' : $home);
  }
  placePanels();
  phone.addListener(placePanels);

  // On phones, focusing opens the keyboard over the smileys
  function focusText() {
    if (!phone.matches) {
      $text.focus();
    }
  }

  $('#show-smileys').click(function () {
    togglePanel(!$(this).hasClass('active'));
    $('#show-all-smileys').removeClass('active');
    $allPanel.hide();
    focusText();
  });
  $('#show-all-smileys').click(function () {
    $(this).toggleClass('active');
    $allPanel.toggle();
    focusText();
  });

  // Add smileys to message
  $('span.fake-link > img.smiley').click(function () {
    var smiley = ' ' + $(this).attr('alt');
    replaceSelection(smiley, $text[0].selectionStart + smiley.length);
  });
})();
