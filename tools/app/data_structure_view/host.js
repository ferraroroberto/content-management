/* Hosts the vendored data-structure viewer in a Streamlit component frame.
 *
 * Speaks the component message protocol directly: the structure arrives as an
 * argument of each render, and "Try again" asks for a new script run. The theme
 * is Streamlit's, which the panel's own light/dark toggle sets.
 */

'use strict';

import { initDataStructure } from './_vendored/data/data-structure/data-structure.js';

const SHEET_MAX = 720;
const SHEET_MIN = 420;

const viewer = document.getElementById('viewer');
let unread = null; // a payload the viewer has not taken yet
let shown = '';
let asked = 0;
let waiting = null; // resolves the viewer's pending ask
let frameHeight = 0;
let sheetWasOpen = false;

function send(type, data) {
  window.parent.postMessage({ isStreamlitMessage: true, type, ...data }, '*');
}

function fetchJson() {
  if (unread) {
    const body = unread;
    unread = null;
    return body;
  }
  return new Promise((resolve) => {
    waiting = resolve;
    asked += 1;
    send('streamlit:setComponentValue', { value: asked, dataType: 'json' });
  });
}

/* Plain http has no clipboard API. The fallback's textarea goes inside the open
 * sheet: the page behind a modal is inert, so a copy made there takes nothing. */
function copyWithSelection(text) {
  const root = document.querySelector('.data-structure-sheet[open]') || document.body;
  const area = document.createElement('textarea');
  area.value = text;
  area.setAttribute('readonly', '');
  area.setAttribute('aria-hidden', 'true');
  area.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;';
  const previous = document.activeElement;
  root.appendChild(area);
  try {
    area.focus();
    area.select();
    area.setSelectionRange(0, text.length);
    return document.execCommand('copy');
  } catch (exc) {
    console.warn('The selection could not be copied:', exc && exc.message);
    return false;
  } finally {
    area.remove();
    if (previous && previous.focus) previous.focus();
  }
}

async function copyText(text) {
  let failure = null;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch (exc) {
      failure = exc;
    }
  }
  if (!copyWithSelection(text)) throw failure || new Error('the browser blocked the clipboard');
}

/* How much of the top of the page the panel's sticky section nav covers once the
 * page is scrolled. On a narrow screen it wraps to several rows. */
function navBottom() {
  try {
    const bar = window.parent.document.querySelector('.st-key-nav-bar');
    if (bar) {
      const stuck = bar.parentElement;
      return (parseFloat(window.parent.getComputedStyle(stuck).top) || 0) + stuck.offsetHeight;
    }
  } catch (exc) {
    console.warn('The page nav could not be measured:', exc && exc.message);
  }
  return 0;
}

/* A modal sheet fills its own document only, so the frame grows while one is open. */
function sheetHeight() {
  let page = SHEET_MAX;
  try {
    page = Math.min(window.parent.innerHeight * 0.85, window.parent.innerHeight - navBottom());
  } catch (exc) {
    console.warn('The page height could not be read:', exc && exc.message);
  }
  return Math.round(Math.max(SHEET_MIN, Math.min(SHEET_MAX, page)));
}

function fit() {
  const open = Boolean(document.querySelector('dialog[open]'));
  const height = open ? sheetHeight() : Math.ceil(viewer.getBoundingClientRect().height);
  if (height && height !== frameHeight) {
    frameHeight = height;
    send('streamlit:setFrameHeight', { height });
  }
  sheetWasOpen = open;
}

/* The grown frame is brought up to sit just below the nav, never under it. */
window.addEventListener('resize', () => {
  if (!sheetWasOpen || !window.frameElement) return;
  window.frameElement.style.scrollMarginTop = navBottom() + 'px';
  window.frameElement.scrollIntoView({ block: 'start' });
});

const structure = initDataStructure(document.getElementById('dataStructure'), { fetchJson, copyText });

window.addEventListener('message', (event) => {
  if (event.source !== window.parent || !event.data || event.data.type !== 'streamlit:render') return;
  const { args, theme } = event.data;
  document.documentElement.dataset.theme = theme && theme.base === 'light' ? 'light' : 'dark';
  // A frame whose color-scheme differs from the page's is painted opaque.
  if (theme && theme.backgroundColor) document.body.style.background = theme.backgroundColor;
  const body = { databases: args.databases };
  const text = JSON.stringify(body);
  if (waiting && args.answered === asked) {
    const resolve = waiting;
    waiting = null;
    shown = text;
    resolve(body);
  } else if (!waiting && text !== shown) {
    shown = text;
    unread = body;
    structure.refresh();
  }
});

new ResizeObserver(fit).observe(viewer);
new MutationObserver(fit).observe(document.body, { subtree: true, childList: true, attributeFilter: ['open'] });

/* The icon sprite has to be in this document for `<use>` to resolve. */
async function addSprite() {
  const res = await fetch('./_vendored/shell/icons/icons-sprite.html');
  if (!res.ok) throw new Error('HTTP ' + res.status);
  document.body.insertAdjacentHTML('afterbegin', await res.text());
}

addSprite().catch((exc) => console.warn('The icons could not be loaded:', exc && exc.message));
send('streamlit:componentReady', { apiVersion: 1 });
