import React from 'react';

// Goes beside every made-up ESDS price or reading, so it can never pass for a real one
export default function SampleTag() {
  return (
    <span
      title="Made up for the demo. Not real ESDS data."
      className="inline-block rounded border border-amber-400 bg-amber-100 px-1 font-sans text-[9px] font-bold leading-4 tracking-wide text-amber-900 dark:border-amber-500/50 dark:bg-amber-500/20 dark:text-amber-200"
    >
      SAMPLE
    </span>
  );
}
