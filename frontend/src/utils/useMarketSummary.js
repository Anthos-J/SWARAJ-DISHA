import { useEffect, useState } from 'react';
import { api } from '../api/client';

// The data version in use and its approved news. It is extra information, so a failure shows nothing.
export default function useMarketSummary() {
  const [summary, setSummary] = useState(null);
  useEffect(() => {
    let current = true;
    api
      .getMarketSummary()
      .then((res) => current && setSummary(res))
      .catch(() => {});
    return () => {
      current = false;
    };
  }, []);
  return summary;
}
