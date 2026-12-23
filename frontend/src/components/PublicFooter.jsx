import React, { useEffect, useState } from 'react';
import { api } from '../api/client';
import { ATTRIBUTION } from '../utils/formatters';

// Required attribution on the supplier and partner pages, which have no app footer
export default function PublicFooter() {
  const [text, setText] = useState(ATTRIBUTION);

  useEffect(() => {
    let current = true;
    api
      .getAttribution()
      .then((res) => current && res.short_footer && setText(res.short_footer))
      .catch(() => {});
    return () => {
      current = false;
    };
  }, []);

  return (
    <footer className="border-t border-hairline pt-4 text-[11px] text-muted">
      <div>SWARAJ DISHA · Global AI Factory Atlas · ESDS Software Solution</div>
      <div className="mt-0.5">{text}</div>
    </footer>
  );
}
