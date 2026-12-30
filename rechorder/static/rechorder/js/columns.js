/* Shows songs in columns. The number of columns is saved on the device, since it depends on the size of the screen.
   It's saved separately for printing, so _columns.html says what to save it as. */

const COLUMNS_MAX = 4;

function getColumnsStorageName() {
    return $('#columns').data('storage-name');
}

function getColumns() {
    // When auto-sizing, use as many as fit with room for a typical line in each, but no more than there are sections
    // (not counting repeats that are just a title)
    const columns = $('#auto-size').prop('checked')
        ? Math.min(window.innerWidth / 350 | 0, $('.song-section:visible:has(.container)').length, getAutoLimit('auto-max-columns'))
        : parseInt(localStorage.getItem(getColumnsStorageName())) || 1;
    return Math.min(Math.max(columns, 1), COLUMNS_MAX);
}

function showColumns() {
    const columns = getColumns();
    // With one column, 'auto' turns columns off completely
    $('.song-columns').css('column-count', columns > 1 ? columns : 'auto');
    $('#div-content').toggleClass('full-width', columns > 1);
    $('#columns-value').text(columns);
    $('#columns-decrease').prop('disabled', columns <= 1);
    $('#columns-increase').prop('disabled', columns >= COLUMNS_MAX);
}

function changeColumns(change) {
    localStorage.setItem(getColumnsStorageName(), getColumns() + change);
    showColumns();
}

$(function() {
    $('#columns-decrease').click(function() {changeColumns(-1);});
    $('#columns-increase').click(function() {changeColumns(1);});

    showColumns();
});
