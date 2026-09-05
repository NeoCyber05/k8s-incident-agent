import React from 'react';
import { NavLink, Outlet } from 'react-router-dom';
import { Activity, Bell, FlaskConical, PlugZap } from 'lucide-react';

export const AppLayout: React.FC = () => {
  return (
    <div className="app-shell">
      <main className="workspace">
        <header className="masthead">
          <div className="brand-lockup">
            <div className="brand-mark" aria-hidden="true"><span /><span /><span /></div>
            <div className="brand-copy">
              <h1>AIOps — Alert &amp; RCA Workspace</h1>
              <p>AIOps signal desk · Điều phối sự cố dựa trên chứng cứ</p>
            </div>
          </div>
          <nav className="product-nav" aria-label="Điều hướng chính">
            <NavLink
              to="/"
              end
              className={({ isActive }) => `nav-link ${isActive ? 'is-active' : ''}`}
            >
              <Bell size={14} />
              <span>Sự cố</span>
            </NavLink>
            <NavLink
              to="/dashboard"
              className={({ isActive }) => `nav-link ${isActive ? 'is-active' : ''}`}
            >
              <Activity size={14} />
              <span>Dashboard</span>
            </NavLink>
            <NavLink
              to="/lab"
              className={({ isActive }) => `nav-link ${isActive ? 'is-active' : ''}`}
            >
              <FlaskConical size={14} />
              <span>AIOpsLAB</span>
            </NavLink>
            <NavLink
              to="/integrations"
              className={({ isActive }) => `nav-link ${isActive ? 'is-active' : ''}`}
            >
              <PlugZap size={14} />
              <span>Integrations</span>
            </NavLink>
          </nav>
          <div className="masthead-actions">
            <span className="live-indicator">Live telemetry</span>
          </div>
        </header>
        <Outlet />
      </main>
    </div>
  );
};
