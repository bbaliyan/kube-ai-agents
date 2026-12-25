// The address of a link can hold data of the task, so a click on a link must not leave the origin of the page.
for (const type of ['click', 'auxclick'])
  addEventListener(type, (event) => {
    const link = event.composedPath().find((node) => node.localName === 'a' || node.localName === 'area')
    if (link && new URL(link.href.baseVal ?? link.href, document.baseURI).origin !== location.origin) event.preventDefault()
  }, true)
