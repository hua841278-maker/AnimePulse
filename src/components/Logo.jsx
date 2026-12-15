import React from 'react';
import './Logo.css';

function Logo({ width = '32px', height = '32px', className = '' }) {
    return (
        <svg
            width={width}
            height={height}
            viewBox="0 0 40 40"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
            className={`logo-svg ${className}`}
            aria-label="AnimePulse logo"
        >
            <defs>
                <linearGradient id="logo-grad-primary" x1="0%" y1="0%" x2="100%" y2="100%">
                    <stop offset="0%" stopColor="#ff6b35" />
                    <stop offset="50%" stopColor="#8b5cf6" />
                    <stop offset="100%" stopColor="#38bdf8" />
                </linearGradient>
                <linearGradient id="logo-grad-accent" x1="0%" y1="100%" x2="100%" y2="0%">
                    <stop offset="0%" stopColor="#38bdf8" />
                    <stop offset="100%" stopColor="#ff6b35" />
                </linearGradient>
                {/* Glow filter */}
                <filter id="logo-glow" x="-30%" y="-30%" width="160%" height="160%">
                    <feGaussianBlur stdDeviation="1.5" result="blur" />
                    <feMerge>
                        <feMergeNode in="blur" />
                        <feMergeNode in="SourceGraphic" />
                    </feMerge>
                </filter>
            </defs>

            {/* Outer spinning ring */}
            <circle
                cx="20"
                cy="20"
                r="18"
                stroke="url(#logo-grad-primary)"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeDasharray="80 30"
                className="logo-ring"
            />

            {/* Heartbeat / ECG pulse line — draws itself in */}
            <path
                d="M 6 20 H 13 L 16 11 L 20 29 L 24 14 L 27 20 H 34"
                stroke="url(#logo-grad-primary)"
                strokeWidth="3"
                strokeLinecap="round"
                strokeLinejoin="round"
                filter="url(#logo-glow)"
                className="logo-pulse-line"
            />

            {/* Star spark — scales in after line draws */}
            <path
                d="M 16 3 L 18 8 L 23 10 L 18 12 L 16 17 L 14 12 L 9 10 L 14 8 Z"
                fill="url(#logo-grad-accent)"
                className="logo-spark"
            />
        </svg>
    );
}

export default Logo;
