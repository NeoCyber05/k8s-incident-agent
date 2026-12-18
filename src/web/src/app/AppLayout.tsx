import React, { useState } from 'react';
import { Search } from 'lucide-react';
import { Outlet } from 'react-router-dom';
import { AppSidebar } from './AppSidebar';
import { CommandPalette } from './CommandPalette';
import { AppLogo } from '../components/AppLogo';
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
  const [isPaletteOpen, setIsPaletteOpen] = useState(false);

  React.useEffect(() => {
    const togglePalette = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setIsPaletteOpen((open) => !open); }
    };
    window.addEventListener('keydown', togglePalette);
    return () => window.removeEventListener('keydown', togglePalette);
  }, []);

  return (
    <AttentionProvider>
      <div className="app-shell operations-shell" data-sidebar-collapsed={isCollapsed}>
        <AppSidebar isCollapsed={isCollapsed} showCollapseControl={!isTabletRail} onToggleCollapsed={toggleCollapsed} onOpenCommandPalette={() => setIsPaletteOpen(true)} />
        <div className="operations-main">
          <header className="mobile-shell-header"><MobileNavigationButton onOpen={() => setIsMobileDrawerOpen(true)} /><AppLogo size={26} /><div><strong>AIOps</strong><span> · Trung tâm vận hành</span></div><button className="mobile-search-button" type="button" onClick={() => setIsPaletteOpen(true)} aria-label="Tìm trang"><Search size={18} /></button></header>
          <main className="workspace"><Outlet /></main>
        </div>
        <MobileNavDrawer isOpen={isMobileDrawerOpen} onClose={() => setIsMobileDrawerOpen(false)} />
        <CommandPalette isOpen={isPaletteOpen} onClose={() => setIsPaletteOpen(false)} />
        <AttentionBubble />
      </div>
    </AttentionProvider>
  );
};
