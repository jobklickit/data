import { mount } from "svelte";
import App from "./App.svelte";
import "./app.css";

document.documentElement.classList.add("js");
try {
  const theme = localStorage.getItem("jobsearch.theme");
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
} catch {
  /* storage blocked: follow the system setting */
}
const target = document.getElementById("app");
if (target) {
  target.replaceChildren();
  mount(App, { target });
}
