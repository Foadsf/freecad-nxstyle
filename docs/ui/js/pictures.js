/* A picture in the text is as wide as the column; a click or a tap opens it at full size. */
document.addEventListener('DOMContentLoaded', function () {
  document.querySelectorAll('.doc .imageblock img').forEach(function (img) {
    if (img.closest('a')) return                      // a card or a picture that already leads somewhere
    var link = document.createElement('a')
    link.className = 'nx-full-size'
    link.href = img.getAttribute('src')
    link.title = 'Open the picture at full size'
    img.parentNode.insertBefore(link, img)
    link.appendChild(img)
  })
})