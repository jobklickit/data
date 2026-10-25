import { mount } from 'svelte';
import App from './App.svelte';

document.documentElement.classList.add('js');
const target = document.getElementById('app');
if (target) {
  target.replaceChildren();
  mount(App, { target });
}
