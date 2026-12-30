// Increase Handler
function _fsIncrease(opt) {;
    size = parseFloat($(opt.selector).css("font-size"));
    size = Math.min(size + opt.sizeInterval, opt.sizeMaximum);
    _fsRender(opt, size);
}

// Decrease Handler
function _fsDecrease(opt) {
    size = parseFloat($(opt.selector).css("font-size"));
    size = Math.max(size - opt.sizeInterval, opt.sizeMinimum);
    _fsRender(opt, size);
}

// Reset Handler
function _fsReset(opt) {
    _fsRender(opt, opt.sizeDefault);
}

// Links to just the lyrics hide the chords without changing the setting saved on the device
let isLyricsOnly = new URLSearchParams(window.location.search).get('lyrics_only') == 'true';

function _fsShowOrHideChords() {
    const show = !isLyricsOnly && localStorage.getItem('chords-disabled') != 'true';
    $('#show-chords').prop('checked', show);
    // Sections marked with a ! have nothing to show without their chords
    $('.block-chord, .song-section.instrumental').toggle(show);
}

// Render
function _fsRender(opt, size) {
    $(opt.selector).css("font-size", size +"px");
    $(opt.buttonIncrease).prop("disabled", (size >= opt.sizeMaximum));
    $(opt.buttonDecrease).prop("disabled", size <= opt.sizeMinimum);
    $(opt.buttonReset).prop("disabled", (size == opt.sizeDefault));
    localStorage.setItem(opt.cookieName, size);
}

var _fs_chord_opt = {
    selector:      ".block-chord",
    sizeMaximum:    48,
    sizeDefault:    20,
    sizeMinimum:    8,
    sizeInterval:   2,
    buttonIncrease: "#fs-c-increase",
    buttonDecrease: "#fs-c-decrease",
    buttonReset:    "#fs-c-reset",
    cookieName:     "font-size-chords",
}

var _fs_lyrics_opt = {
    selector:      ".block-lyric",
    sizeMaximum:    48,
    sizeDefault:    18,
    sizeMinimum:    8,
    sizeInterval:   2,
    buttonIncrease: "#fs-l-increase",
    buttonDecrease: "#fs-l-decrease",
    buttonReset:    "#fs-l-reset",
    cookieName:     "font-size-lyrics",
}

// The auto-sizing settings. Each one's saved under its id, and its default and range are in _formatting.html.
function getAutoLimit(id) {
    return parseInt(localStorage.getItem(id)) || $('#' + id).data('default');
}

function _fsShowAutoLimits() {
    // Stop the minimum and maximum sizes from crossing
    $('#auto-min-size').data('max', getAutoLimit('auto-max-size'));
    $('#auto-max-size').data('min', getAutoLimit('auto-min-size'));
    $('.auto-limit').each(function() {
        const value = getAutoLimit(this.id);
        $(this).find('.spinner-value').text(value);
        $(this).find('[data-change="-1"]').prop('disabled', value <= $(this).data('min'));
        $(this).find('[data-change="1"]').prop('disabled', value >= $(this).data('max'));
    });
}

// The height of what stays at the top of the screen: the header, and the notes if they're locked
function getFixedHeight() {
    return $('#div-header').outerHeight() + ($('.lock-notes #notes-section-container:visible').outerHeight(true) || 0);
}

// Shrinks the text from the maximum size to the minimum, until the song fits between what's fixed at the top and the
// bottom of the screen. The sizes chosen for when auto-sizing's off only set how big the chords and lyrics are next to
// each other.
function _fsAutoSize() {
    const minimum = getAutoLimit('auto-min-size');
    const height = window.innerHeight - getFixedHeight() - 10;
    const maximum = getAutoLimit('auto-max-size');
    const chosen = [_fs_chord_opt, _fs_lyrics_opt].map(opt => parseFloat(localStorage.getItem(opt.cookieName)));
    const [chords, lyrics] = chosen.map(size => size * maximum / Math.max(...chosen));
    const sizes = [['.block-chord', chords], ['.block-lyric', lyrics], ['.section-title', maximum * 0.9]];
    let scale = 1;
    do {
        sizes.forEach(([selector, size]) => $(selector).css('font-size', Math.max(size * scale, minimum) + 'px'));
        scale -= 0.05;
    } while (scale > 0.1&& $('#song').outerHeight() > height);
}

function fsGo() {
    _fsRender(_fs_chord_opt, localStorage.getItem(_fs_chord_opt.cookieName) || _fs_chord_opt.sizeDefault);
    _fsRender(_fs_lyrics_opt,  localStorage.getItem(_fs_lyrics_opt.cookieName) || _fs_lyrics_opt.sizeDefault);
    $('.section-title').css('font-size', '');
    _fsShowOrHideChords();
    _fsShowAutoLimits();
    showColumns();
    const isAuto = $('#auto-size').is(':checked');
    $('#auto-size-settings').toggle(isAuto);
    $('#text-size-settings').toggle(!isAuto);
    if (isAuto) _fsAutoSize();
}

$(function() {
    // Initialize
    $(_fs_chord_opt.buttonIncrease).click(function() {_fsIncrease(_fs_chord_opt);});
    $(_fs_chord_opt.buttonDecrease).click(function() {_fsDecrease(_fs_chord_opt);});
    $(_fs_chord_opt.buttonReset).click(function() {_fsReset(_fs_chord_opt);});
    $('#show-chords').change(function() {
        isLyricsOnly = false;
        localStorage.setItem('chords-disabled', !this.checked);
        fsGo();
    });
    $('.auto-limit button').click(function() {
        const id = $(this).closest('.auto-limit').attr('id');
        localStorage.setItem(id, getAutoLimit(id) + $(this).data('change'));
        fsGo();
    });

    $(_fs_lyrics_opt.buttonIncrease).click(function() {_fsIncrease(_fs_lyrics_opt);});
    $(_fs_lyrics_opt.buttonDecrease).click(function() {_fsDecrease(_fs_lyrics_opt);});
    $(_fs_lyrics_opt.buttonReset).click(function() {_fsReset(_fs_lyrics_opt);});

    fsGo();
});