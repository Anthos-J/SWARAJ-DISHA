import React, { useLayoutEffect, useRef } from 'react';

// The browser's own modal dialog: it keeps focus inside, closes on Escape, blocks the page
// behind it, and returns focus to the button that opened it.
export default function Dialog({ labelledBy, onClose, className = '', children }) {
  const ref = useRef(null);

  useLayoutEffect(() => {
    const dialog = ref.current;
    const opener = document.activeElement;
    if (!dialog.open) dialog.showModal();
    return () => {
      dialog.close();
      if (opener?.isConnected) opener.focus?.();
    };
  }, []);

  return (
    <dialog
      ref={ref}
      aria-labelledby={labelledBy}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className={`m-auto w-[calc(100%-2rem)] overflow-hidden rounded-2xl border border-hairline bg-panel p-0 text-ivory shadow-panel backdrop:bg-stone-900/45 backdrop:backdrop-blur-sm dark:backdrop:bg-black/75 ${className}`}
    >
      {children}
    </dialog>
  );
}
