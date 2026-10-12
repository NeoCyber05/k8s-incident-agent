import React, { useState } from 'react';
import { Outlet } from 'react-router-dom';
import { AppSidebar } from './AppSidebar';
import { MobileNavDrawer, MobileNavigationButton } from './MobileNavDrawer';
import { useSidebarState } from './useSidebarState';
import { AttentionProvider } from '../features/attention/AttentionProvider';
import { AttentionBubble } from '../features/attention/AttentionBubble';
import './shell.css';

function useMediaQuery(query: string) {
  const getMatches = () => window.matchMedia?.(query).matches ?? false;
  const [matches, setMatches] = useState(getMatches);

  React.useEffect(() => {
    const mediaQuery = window.matchMedia?.(query);
    if (!mediaQuery) return undefined;
    const updateMatch = () => setMatches(mediaQuery.matches);
    updateMatch();
    mediaQuery.addEventListener('change', updateMatch);
    return () => mediaQuery.removeEventListener('change', updateMatch);
  }, [query]);

  return matches;
}

export const AppLayout: React.FC = () => {
  const { isCollapsed, toggleCollapsed } = useSidebarState();
  const [isMobileDrawerOpen, setIsMobileDrawerOpen] = useState(false);
  const isTabletRail = useMediaQuery('(max-width: 1120px)');

  return (
    <AttentionProvider>
      <div className="app-shell operations-shell" data-sidebar-collapsed={isCollapsed}>
        <AppSidebar isCollapsed={isCollapsed} showCollapseControl={!isTabletRail} onToggleCollapsed={toggleCollapsed} />
        <div className="operations-main">
          <header className="mobile-shell-header"><MobileNavigationButton onOpen={() => setIsMobileDrawerOpen(true)} /><div><strong>AIOps</strong><span> · Trung tâm vận hành</span></div></header>
          <main className="workspace"><Outlet /></main>
        </div>
        <MobileNavDrawer isOpen={isMobileDrawerOpen} onClose={() => setIsMobileDrawerOpen(false)} />
        <AttentionBubble />
      </div>
    </AttentionProvider>
  );
};
