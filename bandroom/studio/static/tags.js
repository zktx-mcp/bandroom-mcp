// Tags and memos in the studio: tag the selected bars, read and write the memos
// under each tag, and see which strip on the lanes a memo belongs to. Every edit
// goes to the server as the person; the rules live in Python.

import { showError, studio } from "./app.js";

const $ = (id) => document.getElementById(id);
const expanded = new Set(); // tags whose memos are shown whole
let editing = null; // {tag, memo} of the memo being edited, or {tag, reply: true}
let renaming = null; // the tag whose name is being edited

async function post(path, body) {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw data.error;
  return data;
}

async function act(path, body, after) {
  try {
    const data = await post(path, body);
    showError(null, "tags");
    if (after) after(data);
    await studio.reload();
  } catch (err) {
    showError(err, "tags");
  }
}

const trackColorOf = (name) => {
  const colors = ["#5aa9ff", "#f2a65a", "#7bd88f", "#c792ea", "#ff7a90", "#4fd1c5", "#e6c86e", "#9aa5ff"];
  const i = (studio.song?.tracks || []).findIndex((t) => t.track === name);
  return i < 0 ? "#8a909c" : colors[i % colors.length];
};

// Memo text with #name turned into links to that tag; a deleted tag is dimmed.
function memoText(text, mentions) {
  const known = new Map((mentions || []).map((m) => [m.tag, m]));
  const out = document.createElement("div");
  out.className = "memo-text";
  for (const part of text.split(/(#[\p{L}\p{N}_-]{1,40})/u)) {
    const m = part.startsWith("#") && known.get(part.slice(1));
    if (!m) {
      out.append(part);
      continue;
    }
    const link = document.createElement("span");
    link.className = "mention" + (m.deleted ? " gone" : "");
    link.textContent = part;
    link.title = m.deleted ? "This tag was deleted" : "Show this tag";
    link.addEventListener("mouseenter", () => hover(m.tag));
    link.addEventListener("mouseleave", () => hover(null));
    link.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!m.deleted) pick(m.tag);
    });
    out.append(link);
  }
  return out;
}

function hover(name) {
  if (studio.hoverTag === name) return;
  studio.hoverTag = name;
  for (const card of document.querySelectorAll(".tag-card")) card.classList.toggle("lit", card.dataset.tag === name || card.dataset.tag === studio.focusTag);
  studio.redraw?.();
}

function pick(name) {
  studio.focusTag = studio.focusTag === name ? null : name;
  if (studio.focusTag) expanded.add(name);
  render();
  studio.redraw?.();
  const card = document.querySelector(`.tag-card[data-tag="${CSS.escape(name)}"]`);
  card?.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

function button(label, title, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  b.title = title;
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    onClick();
  });
  return b;
}

function editor(initial, placeholder, onSave, onCancel) {
  const box = document.createElement("div");
  box.className = "memo-editor";
  const area = document.createElement("textarea");
  area.value = initial;
  area.placeholder = placeholder;
  area.rows = Math.min(8, Math.max(2, initial.split("\n").length + 1));
  area.addEventListener("click", (e) => e.stopPropagation());
  area.addEventListener("keydown", (e) => {
    e.stopPropagation(); // keep Space and Cmd+Z for the text
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) onSave(area.value);
    if (e.key === "Escape") onCancel();
  });
  box.append(area, button("Save", "Save (Cmd/Ctrl+Enter)", () => onSave(area.value)), button("Cancel", "Cancel (Esc)", onCancel));
  setTimeout(() => area.focus(), 0);
  return box;
}

function memoView(tag, memo) {
  const row = document.createElement("div");
  row.className = "memo" + (memo.deleted ? " gone" : "");
  const head = document.createElement("div");
  head.className = "memo-head";
  head.textContent = `${memo.author === "human" ? "you" : memo.author}${memo.status ? " · " + memo.status : ""}`;
  if (!tag.deleted) {
    if (memo.deleted) {
      head.append(button("Restore", "Bring this memo back", () => act("/api/memos/restore", { tag: tag.tag, memo: memo.memo })));
    } else {
      head.append(
        button("Edit", "Change this memo", () => {
          editing = { tag: tag.tag, memo: memo.memo };
          render();
        }),
        button("Delete", "Delete this memo (it can be restored)", () => act("/api/memos/delete", { tag: tag.tag, memo: memo.memo })),
      );
    }
  }
  row.append(head);
  if (editing && editing.tag === tag.tag && editing.memo === memo.memo) {
    row.append(
      editor(memo.text, "", (text) => act("/api/memos/write", { tag: tag.tag, memo: memo.memo, text }, () => (editing = null)), () => {
        editing = null;
        render();
      }),
    );
  } else {
    const open = expanded.has(tag.tag);
    row.append(memoText(open ? memo.text : memo.text.split("\n")[0], memo.mentions));
  }
  return row;
}

function tagCard(tag) {
  const card = document.createElement("div");
  card.className = "tag-card" + (tag.deleted ? " gone" : "") + (studio.focusTag === tag.tag ? " lit" : "");
  card.dataset.tag = tag.tag;
  const at = tag.location;
  const where = !at ? "whole song" : at.missing ? "no longer in the song" : at.labels.join(" ");
  const head = document.createElement("div");
  head.className = "tag-head";
  let name = document.createElement("span");
  name.className = "tag-name";
  name.textContent = `#${tag.tag}`;
  if (renaming === tag.tag) {
    name = document.createElement("input");
    name.className = "tag-rename";
    name.value = tag.tag;
    name.title = "Enter to rename, Esc to keep the name";
    name.addEventListener("click", (e) => e.stopPropagation());
    name.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") {
        renaming = null;
        render();
      }
      if (e.key !== "Enter") return;
      const next = name.value.trim();
      renaming = null;
      if (!next || next === tag.tag) return void render();
      act("/api/tags/set", { tag: tag.tag, new_name: next }, () => {
        if (studio.focusTag === tag.tag) studio.focusTag = next;
        if (expanded.delete(tag.tag)) expanded.add(next);
      });
    });
    setTimeout(() => name.select(), 0);
  }
  const place = document.createElement("span");
  place.className = "hint";
  place.textContent = `${where} · ${tag.author === "human" ? "you" : tag.author}`;
  head.append(name, place);
  if (tag.deleted) {
    head.append(button("Restore", "Bring this tag back with its memos", () => act("/api/tags/restore", { tag: tag.tag })));
  } else {
    head.append(
      button("Rename", "Rename this tag", () => {
        renaming = tag.tag;
        render();
      }),
      button("Delete", "Delete this tag and its memos (it can be restored)", () => act("/api/tags/delete", { tag: tag.tag })),
    );
  }
  card.append(head);
  const shown = tag.memos.filter((m) => showDeleted() || !m.deleted);
  const open = expanded.has(tag.tag);
  for (const memo of open ? shown : shown.slice(0, 1)) card.append(memoView(tag, memo));
  if (!open && shown.length > 1) {
    const more = document.createElement("div");
    more.className = "hint";
    more.textContent = `${shown.length - 1} more`;
    card.append(more);
  }
  if (!tag.deleted && open) {
    if (editing && editing.tag === tag.tag && editing.reply) {
      card.append(
        editor("", "Write a memo or a reply. #name points at a tag, @ai.main calls the AI.", (text) => act("/api/memos/write", { tag: tag.tag, text }, () => (editing = null)), () => {
          editing = null;
          render();
        }),
      );
    } else {
      card.append(
        button(shown.length ? "Reply" : "Write a memo", "Write under this tag", () => {
          editing = { tag: tag.tag, reply: true };
          render();
        }),
      );
    }
  }
  card.addEventListener("click", () => {
    if (expanded.has(tag.tag) && studio.focusTag === tag.tag) expanded.delete(tag.tag);
    else expanded.add(tag.tag);
    studio.focusTag = expanded.has(tag.tag) ? tag.tag : null;
    render();
    studio.redraw?.();
  });
  card.addEventListener("mouseenter", () => hover(tag.tag));
  card.addEventListener("mouseleave", () => hover(null));
  return card;
}

const showDeleted = () => $("memos-deleted").checked;

// Memos are grouped under the track the tag is on (its first track), in track order; tags on every track or on the whole song come last.
function render() {
  const song = studio.song;
  const list = $("memo-list");
  if (!song) return;
  const authors = [...new Set((song.tags || []).flatMap((t) => [t.author, ...t.memos.map((m) => m.author)]))].sort();
  const pickAuthor = $("memos-author");
  const chosen = pickAuthor.value;
  pickAuthor.replaceChildren(new Option("everyone", ""), ...authors.map((a) => new Option(a === "human" ? "you" : a, a, false, a === chosen)));
  const by = (t) => !chosen || t.author === chosen || t.memos.some((m) => m.author === chosen);
  const tags = (song.tags || []).filter((t) => (showDeleted() || !t.deleted) && by(t));
  const live = (song.tags || []).filter((t) => !t.deleted).length;
  $("memos-count").textContent = live ? `${live} tag${live === 1 ? "" : "s"}` : "Select bars on the tracks, then Tag";
  const groups = new Map(song.tracks.map((t) => [t.track, []]));
  const rest = [];
  for (const tag of tags) {
    const first = tag.location?.tracks?.[0];
    (first && groups.has(first) ? groups.get(first) : rest).push(tag);
  }
  const blocks = [];
  for (const [track, members] of groups) {
    if (!members.length) continue;
    blocks.push(group(track, trackColorOf(track), members));
  }
  if (rest.length) blocks.push(group("Every track and the whole song", "#8a909c", rest));
  list.replaceChildren(...blocks);
}

function group(title, color, tags) {
  const box = document.createElement("div");
  box.className = "memo-group";
  box.style.borderLeftColor = color;
  const head = document.createElement("div");
  head.className = "memo-group-title";
  head.textContent = title;
  box.append(head, ...tags.map(tagCard));
  return box;
}

$("selection-tag").addEventListener("click", (e) => {
  e.currentTarget.blur();
  const chosen = studio.selection?.();
  if (!chosen) return;
  act("/api/tags/create", { tracks: chosen.tracks, from_bar: chosen.from_bar, to_bar: chosen.to_bar }, (made) => {
    expanded.add(made.tag);
    studio.focusTag = made.tag;
    editing = { tag: made.tag, reply: true }; // write the first memo right away
    $("memos").hidden = false;
    $("memos-hide").textContent = "Hide";
  });
});

$("memos-hide").addEventListener("click", (e) => {
  const list = $("memo-list");
  list.hidden = !list.hidden;
  e.currentTarget.textContent = list.hidden ? "Show" : "Hide";
  e.currentTarget.blur();
});
$("memos-collapse").addEventListener("click", (e) => {
  const tags = studio.song?.tags || [];
  const all = tags.length && tags.every((t) => expanded.has(t.tag));
  expanded.clear();
  if (!all) for (const t of tags) expanded.add(t.tag);
  e.currentTarget.textContent = all ? "Expand all" : "Collapse all";
  e.currentTarget.blur();
  render();
});
$("memos-author").addEventListener("change", render);
$("memos-deleted").addEventListener("change", render);
document.addEventListener("tag-picked", (e) => pick(e.detail));
document.addEventListener("song", () => {
  if (studio.focusTag && !(studio.song.tags || []).some((t) => t.tag === studio.focusTag)) studio.focusTag = null;
  if ((editing || renaming) && ["TEXTAREA", "INPUT"].includes(document.activeElement?.tagName)) return; // do not throw away what is being typed
  render();
});
if (studio.song) render(); // the first song may have loaded before this script
