// regex
// http://james.padolsey.com/javascript/regex-selector-for-jquery/
jQuery.expr[':'].regex = function(elem, index, match) {
var matchParams = match[3].split(','),
    validLabels = /^(data|css):/,
    attr = {
        method: matchParams[0].match(validLabels) ?
                    matchParams[0].split(':')[0] : 'attr',
        property: matchParams.shift().replace(validLabels,'')
    },
    regexFlags = 'ig',
    regex = new RegExp(matchParams.join('').replace(/^\s+|\s+$/g,''), regexFlags);
return regex.test(jQuery(elem)[attr.method](attr.property));
};

// Replace the selection of a text field, then move the caret and scroll to it.
// execCommand is deprecated but it is the only way to keep the undo history.
function replaceSelection($textarea, text, caret) {
    var el = $textarea[0];
    el.focus();
    if (!document.execCommand('insertText', false, text)) {
        el.setRangeText(text);
    }
    el.setSelectionRange(caret, caret);
    // Focusing again scrolls to the caret
    el.blur();
    el.focus();
}

// Document ready jquery
$(document).ready(function (){
  // Dark theme toggle: flip the `dark` class on <html> and remember the choice.
  // The class is applied pre-paint by an inline script in base.html.
  $('.theme-toggle').on('click', function (e) {
    e.preventDefault();
    var isDark = document.documentElement.classList.toggle('dark');
    try {
      localStorage.setItem('theme', isDark ? 'dark' : 'light');
    } catch (err) {}
  });

  // Post customization
  $('.panel-body .panel').remove();  // Remove inner spoiler tags
  $('blockquote blockquote').remove();
  $('.post-content a').attr('target', '_blank');
  $('.post-content div.embed-responsive').next('a').remove();
  $('.post-content video').next('a').remove();

  // Repair post_path template rendering in post_list
  var $postCrumb = $('a.post-crumb');
  if ( !$postCrumb.parent().next().length ) {
    $postCrumb.parent().addClass('active');
    $postCrumb.replaceWith(function () {
      return document.createTextNode($(this).text());
    });
  }

  // Move messages after breadcrumb
  $('.breadcrumb').first().after($('.messages'));

  // Animate poll results
  var $chart = $('.poll-chart');
  var $bar = $('.poll-bar');
  var highestNumber = 0;
  var sum = 0;
  // Get highest number and use that as 100%
  $chart.find($bar).each(function () {
      var num = parseInt($(this).text(),10);
      sum += num;
      if (num > highestNumber) {
          highestNumber = num;
      }
  });
  // Set the progress bar data
  $chart.find($bar).each(function () {
      let num = $(this).text();
      // Convert to percentage and round
      let dispPerc = Math.round((num / highestNumber) * 100);
      let realPerc = Math.round((num / sum) * 100);
      if(!isNaN(realPerc) && realPerc !== 0) {
          $(this).animate({width: dispPerc + '%'}, {duration:'fast'});
          $(this).text(Math.round(realPerc) + '%');
          $(this).attr('aria-valuenow', dispPerc);
      } else {
          $(this).text('');
      }
  });
  // PostView author popover
  // Bootstrap strips unknown attributes: allow those that open the PM modal
  var whiteList = $.fn.popover.Constructor.DEFAULTS.whiteList;
  $('.author').popover({
    html: true,
    whiteList: $.extend({}, whiteList, {
      a: whiteList.a.concat('data-toggle', 'data-target')
    }),
    trigger: 'focus',
    placement: 'bottom',
  });
  var fullEditorUrl = $('#full-editor-link').attr('href');
  $(document).on('click', '.send-pm', function () {
    var user = $(this).parents('div.popover').siblings('a.author');
    var user_id = user.attr('data-id');
    var user_name = user.text();
    $('#pmModal').text('Envoyer un message privé à ' + user_name);
    $('.modal-content #id_recipient').attr('value', user_id);
    $('#full-editor-link').attr('href', fullEditorUrl + '/' + user_id + '/');
  });

  // Give spoiler tags unique ids and hyperlink adresses
  $('div[id^=\'spoiler-panel\']').attr('id', function (index) {
    return 'spoiler-panel-' + (index+1);
  });
  $('a[href^=\'#spoiler-panel\']').attr('href', function (index) {
    return '#spoiler-panel-' + (index+1);
  });
});

// Online presence heartbeat
(function () {
  var PING_INTERVAL = 30000;
  var csrf = document.querySelector('meta[name="csrf-token"]');
  if (!csrf) return;
  function ping() {
    if (document.hidden) return;
    fetch('/user/ping/', {
      method: 'POST',
      headers: {'X-CSRFToken': csrf.content},
      credentials: 'same-origin'
    }).catch(function () {});
  }
  ping();
  setInterval(ping, PING_INTERVAL);
  document.addEventListener('visibilitychange', ping);
})();
