interface BriefReadyLogoProps {
  size?: number;
  className?: string;
}

export function BriefReadyLogo({ size = 34, className }: BriefReadyLogoProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      className={className}
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient
          id="br-logo-bg"
          x1="6"
          y1="4"
          x2="58"
          y2="60"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="#4A7C54" />
          <stop offset="100%" stopColor="#1E3F29" />
        </linearGradient>
      </defs>
      <rect x="2" y="2" width="60" height="60" rx="16" fill="url(#br-logo-bg)" />
      <path
        d="M18 13h19l9 9v27a3 3 0 0 1-3 3H18a3 3 0 0 1-3-3V16a3 3 0 0 1 3-3z"
        fill="#FFFFFF"
      />
      <path d="M37 13l9 9h-6a3 3 0 0 1-3-3v-6z" fill="#C9DEC8" />
      <rect x="21" y="26" width="18" height="3.2" rx="1.6" fill="#2F5D3A" />
      <rect x="21" y="34" width="14" height="3.2" rx="1.6" fill="#7FA37F" />
      <rect x="21" y="42" width="10" height="3.2" rx="1.6" fill="#B4CCB4" />
      <circle
        cx="43"
        cy="43"
        r="10.5"
        fill="#1E9E6B"
        stroke="#FFFFFF"
        strokeWidth="2.5"
      />
      <path
        d="M38.2 43.2l3.1 3.1 6.3-6.6"
        stroke="#FFFFFF"
        strokeWidth="2.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
