import React, { useRef, useEffect, useState } from 'react';

const lazyImgCache = {};

function getSkinPrefix() {
  const d = new Date();
  const m = d.getMonth() + 1;
  const day = d.getDate();
  if (m === 10 && day >= 25 && day <= 31) return 'halloween';
  if (m === 12 && day >= 20 && day <= 31) return 'xmas';
  if (m === 7 || m === 8) return 'summer';
  return 'default';
}

function getLazyImg(expression) {
  const skin = getSkinPrefix();
  const cacheKey = `${skin}_${expression}`;
  
  if (!lazyImgCache[cacheKey]) {
    // Determine the path based on skin
    const loadPromise = async () => {
      try {
        if (skin === 'default') {
          if (expression === 'idle') return (await import('../assets/chibi_mascot.webp')).default;
          return (await import(`../assets/chibi_mascot_${expression}.webp`)).default;
        } else {
          // For seasonal skins
          return (await import(`../assets/chibi_mascot_${skin}_${expression}.webp`)).default;
        }
      } catch (e) {
        // Fallback to default skin if expression not found in seasonal
        console.warn(`Missing skin image for ${skin}_${expression}, falling back to default.`);
        if (expression === 'idle') return (await import('../assets/chibi_mascot.webp')).default;
        return (await import(`../assets/chibi_mascot_${expression}.webp`)).default;
      }
    };
    lazyImgCache[cacheKey] = loadPromise();
  }
  return lazyImgCache[cacheKey];
}

/* =====================================================
   Spring physics helper
   ===================================================== */
function spring(pos, vel, target, stiff = 170, damp = 16, dt = 1 / 60) {
  const f = stiff * (target - pos) - damp * vel;
  const nv = vel + f * dt;
  const np = pos + nv * dt;
  return [np, nv];
}

/* =====================================================
   ChibiMascot — Image based with spring physics
   ===================================================== */
export default function ChibiMascot({ isDragging, clickTrigger, expressionState = 'idle' }) {
  const containerRef = useRef(null);
  const imgRef = useRef(null);
  const rafRef = useRef(null);
  const mouseRef = useRef({ x: 0, y: 0 });
  const timeRef = useRef(0);
  const [imgSrc, setImgSrc] = useState(null);

  /* ---- Spring state: [position, velocity] ---- */
  const S = useRef({
    y: [0, 0],
    rot: [0, 0],
    scaleY: [1, 0],
    scaleX: [1, 0]
  });

  const animRef = useRef({ name: 'idle', start: 0, dur: 0 });

  /* ---- Mouse tracking ---- */
  useEffect(() => {
    const onMove = (e) => {
      mouseRef.current.x = (e.clientX / window.innerWidth) * 2 - 1;
      mouseRef.current.y = -(e.clientY / window.innerHeight) * 2 + 1;
    };
    window.addEventListener('mousemove', onMove);
    return () => window.removeEventListener('mousemove', onMove);
  }, []);

  /* ---- Lazy-load expression image when expression changes ---- */
  useEffect(() => {
    let cancelled = false;
    const schedule = window.requestIdleCallback || ((cb) => window.setTimeout(cb, 1200));
    const cancel = window.cancelIdleCallback || window.clearTimeout;
    const id = schedule(() => {
      getLazyImg(expressionState).then(src => {
        if (!cancelled) setImgSrc(src);
      });
    }, { timeout: 2500 });

    return () => {
      cancelled = true;
      cancel(id);
    };
  }, [expressionState]);

  /* ---- Trigger random animation on click ---- */
  useEffect(() => {
    if (clickTrigger <= 0) return;
    const list = ['jump', 'bow', 'dance', 'spin'];
    const durs = { jump: 1.5, bow: 1.8, dance: 2.5, spin: 1.8 };
    const cur = animRef.current.name;
    let pick;
    do { pick = list[Math.floor(Math.random() * list.length)]; }
    while (pick === cur && list.length > 1);
    animRef.current = { name: pick, start: timeRef.current, dur: durs[pick] };
  }, [clickTrigger]);

  /* ---- Main animation loop ---- */
  useEffect(() => {
    let last = performance.now();

    function tick(now) {
      const dt = Math.min((now - last) / 1000, 0.05);
      last = now;
      timeRef.current += dt;
      const t = timeRef.current;
      const s = S.current;
      const a = animRef.current;
      const el = t - a.start;
      const p = a.dur > 0 ? Math.min(el / a.dur, 1) : 1;

      /* --- Default idle targets --- */
      let targetY = Math.sin(t * 2) * 8;
      let targetRot = mouseRef.current.x * 15 + Math.sin(t * 1.5) * 2;
      let targetScaleY = 1 + Math.sin(t * 4) * 0.03;
      let targetScaleX = 1 - Math.sin(t * 4) * 0.02;

      /* --- Animation overrides --- */
      if (a.name !== 'idle' && p < 1) {
        switch (a.name) {
          case 'jump': {
            const arc = Math.sin(p * Math.PI);
            targetY = -arc * 60;
            targetScaleY = 1 + arc * 0.2;
            targetScaleX = 1 - arc * 0.1;
            targetRot = Math.sin(p * Math.PI * 2) * 10;
            break;
          }
          case 'bow': {
            const bw = p < 0.35 ? p / 0.35 : p > 0.7 ? (1 - (p - 0.7) / 0.3) : 1;
            targetRot = bw * 25;
            targetScaleY = 1 - bw * 0.15;
            targetY = bw * 15;
            break;
          }
          case 'dance': {
            const beat = Math.sin(p * Math.PI * 10);
            targetRot = beat * 15;
            targetY = Math.abs(Math.sin(p * Math.PI * 10)) * -20;
            targetScaleX = 1 + beat * 0.05;
            break;
          }
          case 'spin': {
            // CSS 3D spin
            targetRot = p * 360;
            targetY = Math.sin(p * Math.PI) * -30;
            break;
          }
          default: break;
        }
      } else if (a.name !== 'idle' && p >= 1) {
        animRef.current = { name: 'idle', start: t, dur: 0 };
      }

      /* --- Drag overrides --- */
      if (isDragging) {
        targetRot = 15;
        targetY = -20;
        targetScaleY = 1.1;
        targetScaleX = 0.95;
      }

      /* --- Update springs --- */
      const upd = (key, tgt, st = 170, dm = 16) => {
        s[key] = spring(s[key][0], s[key][1], tgt, st, dm, dt);
      };

      upd('y', targetY, 160, 15);
      
      if (a.name === 'spin' && p < 1) {
          s.rot = [targetRot, 0]; // bypass spring for full spin
      } else {
          upd('rot', targetRot, 140, 14);
      }
      
      upd('scaleY', targetScaleY, 200, 20);
      upd('scaleX', targetScaleX, 200, 20);

      /* Apply */
      if (containerRef.current) {
        const rotY = a.name === 'spin' ? `rotateY(${s.rot[0]}deg)` : `rotate(${s.rot[0]}deg)`;
        containerRef.current.style.transform = `translateY(${s.y[0]}px) ${rotY} scale(${s.scaleX[0]}, ${s.scaleY[0]})`;
      }

      rafRef.current = requestAnimationFrame(tick);
    }

    rafRef.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafRef.current);
  }, [isDragging]);

  return (
    <div 
      ref={containerRef}
      style={{ 
        width: '100%', 
        height: '100%', 
        transformOrigin: 'bottom center',
        willChange: 'transform'
      }}
    >
      {imgSrc ? (
        <img
          ref={imgRef}
          src={imgSrc}
          alt="Chibi Mascot"
          loading="lazy"
          decoding="async"
          style={{
            width: '100%',
            height: '100%',
            objectFit: 'contain',
            pointerEvents: 'none',
            userSelect: 'none'
          }}
        />
      ) : (
        <div
          data-testid="chibi-mascot-placeholder"
          aria-hidden="true"
          style={{
            width: '100%',
            height: '100%'
          }}
        />
      )}
    </div>
  );
}
