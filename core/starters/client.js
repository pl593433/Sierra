const form = document.querySelector('#add');
const field = document.querySelector('#title');
const statusLine = document.querySelector('#status');
const list = document.querySelector('#tasks');
async function refresh(event) {
  event?.preventDefault();
  const save = document.querySelector('#save');
  save.disabled = true;
  try {
    const endpoint = '/api/v1/tasks';
    if (event) {
      const result = await fetch(endpoint, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({title: field.value})
      });
      if (!result.ok) throw new Error();
      form.reset();
    }
    const response = await fetch(endpoint);
    if (!response.ok) throw new Error();
    const items = await response.json();
    list.replaceChildren(...items.map(item => {
      const li = document.createElement('li');
      li.textContent = item.title;
      return li;
    }));
    statusLine.textContent = items.length ? 'Saved locally' : 'No tasks yet';
  } catch {
    statusLine.textContent = 'Could not update your tasks. Check the server and try again.';
  } finally {
    save.disabled = false;
  }
}
form.addEventListener('submit', refresh);
refresh();
