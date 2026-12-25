import { createRoot } from 'react-dom/client';
import './style/tokens.css';
import './style/base.css';
import './style/pieces.css';
import './style/phone.css';
import './style/pc.css';
import { boot, changed, gate } from './core/desk';
import { follow, open, start } from './core/route';
import { App } from './ui/shell';

if (window.top === window) {                                   // dentro la cornice di un altro sito non si mostra niente
  document.documentElement.dataset.theme = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  gate.open = follow;
  boot().then(waiting => {
    start(); if (waiting) open('stop');                        // l'app era stata chiusa mentre un blocco aspettava la rete
    createRoot(document.getElementById('app')!).render(<App />); changed();
  });
}
