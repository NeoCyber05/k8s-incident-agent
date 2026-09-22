import { useCallback, useEffect, useState } from 'react';

const storageKey = 'aiops.sidebar.collapsed';
const readCollapsed = () => { try { return window.localStorage.getItem(storageKey) === 'true'; } catch { return false; } };

export function useSidebarState() {
  const [isCollapsed, setIsCollapsed] = useState(readCollapsed);
  useEffect(() => { try { window.localStorage.setItem(storageKey, String(isCollapsed)); } catch { /* Storage is optional. */ } }, [isCollapsed]);
  const toggleCollapsed = useCallback(() => setIsCollapsed((collapsed) => !collapsed), []);
  return { isCollapsed, toggleCollapsed };
}
