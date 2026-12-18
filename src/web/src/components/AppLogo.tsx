import React, { useId } from 'react';

// Heptagon = the K8s cluster, dots = nodes, four-point spark = the AI agent working inside it.
export const AppLogo: React.FC<{ size?: number; className?: string }> = ({ size = 30, className }) => {
  const id = useId().replace(/:/g, '');
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id={`${id}-bg`} x1="2" y1="2" x2="30" y2="30" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#7AB6FF" />
          <stop offset="1" stopColor="#3DD39A" />
        </linearGradient>
        <linearGradient id={`${id}-shine`} x1="16" y1="0" x2="16" y2="18" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#fff" stopOpacity=".35" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill={`url(#${id}-bg)`} />
      <rect width="32" height="32" rx="9" fill={`url(#${id}-shine)`} />
      <path d="M16 5.2 24.7 9.4 26.9 18.8 20.9 26.4H11.1L5.1 18.8 7.3 9.4Z" fill="none" stroke="#06101C" strokeWidth="2" strokeLinejoin="round" />
      <path d="M16 10.2C16.7 14.3 17.7 15.3 21.8 16 17.7 16.7 16.7 17.7 16 21.8 15.3 17.7 14.3 16.7 10.2 16 14.3 15.3 15.3 14.3 16 10.2Z" fill="#06101C" />
      <circle cx="16" cy="5.2" r="1.9" fill="#06101C" />
      <circle cx="26.9" cy="18.8" r="1.9" fill="#06101C" />
      <circle cx="11.1" cy="26.4" r="1.9" fill="#06101C" />
    </svg>
  );
};
