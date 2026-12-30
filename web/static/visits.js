// Visits are counted by Vercel Web Analytics, without cookies. It gets only the
// page's path: whatever stands after the "?" or "#", like a search, is cut off first.
window.vaq = [["beforeSend", (event) => ({ ...event, url: event.url.split(/[?#]/)[0] })]];
