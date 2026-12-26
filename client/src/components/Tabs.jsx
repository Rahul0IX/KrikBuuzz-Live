import { useRef } from 'react';

/** Accessible tabs: arrow keys, Home and End move between them; the active tab is the only one in the tab order. */
export default function Tabs({ label, tabs, active, onChange, idPrefix }) {
  const refs = useRef({});
  function onKeyDown(e) {
    const i = tabs.findIndex((t) => t.id === active);
    let next = null;
    if (e.key === 'ArrowRight') next = (i + 1) % tabs.length;
    else if (e.key === 'ArrowLeft') next = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = tabs.length - 1;
    if (next === null) return;
    e.preventDefault();
    onChange(tabs[next].id);
    refs.current[tabs[next].id]?.focus();
  }
  return (
    <div className="tabs" role="tablist" aria-label={label} onKeyDown={onKeyDown}>
      {tabs.map((t) => (
        <button key={t.id} type="button" role="tab" id={`${idPrefix}-tab-${t.id}`}
                aria-selected={active === t.id} aria-controls={`${idPrefix}-panel-${t.id}`}
                tabIndex={active === t.id ? 0 : -1} ref={(el) => { refs.current[t.id] = el; }}
                onClick={() => onChange(t.id)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}
