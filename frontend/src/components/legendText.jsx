import React from 'react';

// Legend names in normal text colour; the swatch beside them carries the series colour
export default function legendText(name) {
  return <span className="text-muted">{name}</span>;
}
