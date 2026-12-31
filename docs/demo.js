const sample = document.querySelector('.sample')
const buttons = sample.querySelectorAll('button')
for (const button of buttons) {
  button.addEventListener('click', () => {
    for (const other of buttons) other.setAttribute('aria-pressed', String(button === other))
    sample.dataset.app = button.textContent
    document.querySelector('#shown').textContent = button.textContent + ' · Same four messages'
  })
}
const copy = document.querySelector('#copy')
const commands = document.querySelector('#commands')
copy.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(commands.textContent)
    copy.textContent = 'Copied ✓'
  } catch {
    const range = document.createRange()
    range.selectNodeContents(commands)
    const selection = window.getSelection()
    selection.removeAllRanges()
    selection.addRange(range)
    copy.textContent = 'Selected · Copy manually'
  }
})
