// Replace the results only, preserving the project filters and any issue draft.
async function refreshIssues() {
  try {
    if (!document.hidden) {
      const response = await fetch(location.href, {cache: 'no-store'});
      if (response.ok) {
        const updated = new DOMParser().parseFromString(await response.text(), 'text/html');
        for (const id of ['issue-results', 'issue-count']) {
          const next = updated.getElementById(id);
          if (next) document.getElementById(id).replaceWith(next);
        }
      }
    }
  } finally {
    window.setTimeout(() => refreshIssues().catch(() => {}), 30000);
  }
}
window.setTimeout(() => refreshIssues().catch(() => {}), 3000);
