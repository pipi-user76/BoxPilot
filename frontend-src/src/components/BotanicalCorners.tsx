/**
 * Animated tropical botanical corner accents (bottom-left & top-right).
 *
 * Layered monstera, banana leaves, soft sage palm fronds, and hibiscus blossoms
 * anchored at the viewport corners with gentle, staggered breeze sway animations.
 */

import React from 'react';

interface FlowerProps {
  x: number;
  y: number;
  scale?: number;
  rotate?: number;
  variant: 'yellow' | 'pink' | 'cream';
  stamenAngle?: number;
}

const FLOWER_PALETTE = {
  yellow: {
    petal: '#F6C231',
    petalShade: '#E89E1B',
    petalLight: '#FCE07A',
    throat: '#D93B32',
    stamen: '#E24E5B',
    pollen: '#FDE073',
  },
  pink: {
    petal: '#F496A8',
    petalShade: '#E06782',
    petalLight: '#FBC5D0',
    throat: '#C9385A',
    stamen: '#D94B69',
    pollen: '#FFE699',
  },
  cream: {
    petal: '#FFFDF7',
    petalShade: '#EFE5D1',
    petalLight: '#FFFFFF',
    throat: '#E0483C',
    stamen: '#E56258',
    pollen: '#F8CA4D',
  },
} as const;

const HibiscusFlower: React.FC<FlowerProps> = ({
  x,
  y,
  scale = 1,
  rotate = 0,
  variant,
  stamenAngle = -38,
}) => {
  const c = FLOWER_PALETTE[variant];
  const petalAngles = [0, 72, 144, 216, 288];

  return (
    <g transform={`translate(${x} ${y}) rotate(${rotate}) scale(${scale})`}>
      {petalAngles.map((deg) => (
        <g key={deg} transform={`rotate(${deg})`}>
          {/* Main scalloped hibiscus petal */}
          <path
            d="M 0,0 C -16,-14 -28,-38 -15,-56 C -6,-67 6,-67 15,-56 C 28,-38 16,-14 0,0 Z"
            fill={c.petal}
            stroke={c.petalShade}
            strokeWidth="0.9"
            strokeOpacity="0.45"
          />
          {/* Soft upper petal highlight */}
          <path
            d="M 0,-8 C -9,-22 -14,-40 -6,-52 C -1,-58 4,-58 8,-52 C 13,-42 8,-22 0,-8 Z"
            fill={c.petalLight}
            opacity="0.42"
          />
          {/* Warm base vein shading */}
          <path
            d="M 0,-2 C -5,-12 -7,-22 -3,-32 M 0,-2 C 4,-12 7,-21 4,-30 M 0,-2 L 0,-36"
            fill="none"
            stroke={c.petalShade}
            strokeWidth="1.2"
            strokeLinecap="round"
            opacity="0.55"
          />
        </g>
      ))}

      {/* Deep crimson-coral center throat */}
      <circle cx="0" cy="0" r="10.5" fill={c.throat} opacity="0.88" />
      {petalAngles.map((deg) => (
        <path
          key={`t-${deg}`}
          d="M 0,0 L -3.5,-16 L 0,-19 L 3.5,-16 Z"
          fill={c.throat}
          opacity="0.52"
          transform={`rotate(${deg})`}
        />
      ))}

      {/* Delicate arching hibiscus stamen & pollen buds */}
      <g transform={`rotate(${stamenAngle})`}>
        <path
          d="M 0,0 Q 8,-24 3,-52"
          fill="none"
          stroke={c.stamen}
          strokeWidth="3.2"
          strokeLinecap="round"
        />
        <path
          d="M 0,0 Q 8,-24 3,-52"
          fill="none"
          stroke="#FFD4D8"
          strokeWidth="1.1"
          strokeLinecap="round"
          opacity="0.7"
        />
        {[
          [-6, -38],
          [10, -34],
          [-5, -46],
          [11, -43],
          [-2, -54],
          [7, -53],
          [3, -58],
        ].map(([px, py], i) => (
          <g key={i}>
            <line
              x1="4"
              y1={py + 4}
              x2={px}
              y2={py}
              stroke={c.stamen}
              strokeWidth="0.9"
              opacity="0.75"
            />
            <circle cx={px} cy={py} r="2.4" fill={c.pollen} />
          </g>
        ))}
      </g>
    </g>
  );
};

interface PalmFrondProps {
  x: number;
  y: number;
  scale?: number;
  rotate?: number;
  color: string;
  ribColor?: string;
  flipX?: boolean;
}

const PalmFrond: React.FC<PalmFrondProps> = ({
  x,
  y,
  scale = 1,
  rotate = 0,
  color,
  ribColor = '#D5EFE3',
  flipX = false,
}) => {
  const leaflets = [
    { t: 0.14, len: 52, ang: -56 },
    { t: 0.24, len: 68, ang: -52 },
    { t: 0.34, len: 78, ang: -47 },
    { t: 0.45, len: 82, ang: -42 },
    { t: 0.56, len: 76, ang: -37 },
    { t: 0.67, len: 64, ang: -31 },
    { t: 0.78, len: 48, ang: -24 },
    { t: 0.88, len: 30, ang: -16 },
  ];

  return (
    <g
      transform={`translate(${x} ${y}) rotate(${rotate}) scale(${flipX ? -scale : scale} ${scale})`}
    >
      {/* Curved central spine */}
      <path
        d="M 0,0 Q 12,-95 6,-198"
        fill="none"
        stroke={color}
        strokeWidth="3.4"
        strokeLinecap="round"
      />
      {leaflets.map(({ t, len, ang }, idx) => {
        const sy = -t * 195;
        const sx = Math.sin(t * Math.PI) * 9;
        return (
          <React.Fragment key={idx}>
            <path
              d={`M ${sx},${sy} Q ${sx - len * 0.45},${sy - len * 0.35} ${sx - len},${sy - len * 0.14} Q ${sx - len * 0.48},${sy - len * 0.08} ${sx},${sy + 6} Z`}
              fill={color}
              transform={`rotate(${ang * 0.18} ${sx} ${sy})`}
            />
            <path
              d={`M ${sx},${sy} Q ${sx + len * 0.45},${sy - len * 0.35} ${sx + len},${sy - len * 0.14} Q ${sx + len * 0.48},${sy - len * 0.08} ${sx},${sy + 6} Z`}
              fill={color}
              transform={`rotate(${-ang * 0.18} ${sx} ${sy})`}
            />
          </React.Fragment>
        );
      })}
      {/* Tip leaflet */}
      <path d="M 6,-184 Q 0,-212 6,-228 Q 13,-212 6,-184 Z" fill={color} />
      {/* Delicate central highlight */}
      <path
        d="M 0,-4 Q 12,-95 6,-196"
        fill="none"
        stroke={ribColor}
        strokeWidth="1"
        opacity="0.4"
      />
    </g>
  );
};

interface MonsteraLeafProps {
  x: number;
  y: number;
  scale?: number;
  rotate?: number;
  color: string;
  veinColor: string;
}

const MonsteraLeaf: React.FC<MonsteraLeafProps> = ({
  x,
  y,
  scale = 1,
  rotate = 0,
  color,
  veinColor,
}) => (
  <g transform={`translate(${x} ${y}) rotate(${rotate}) scale(${scale})`}>
    {/* Stem */}
    <path d="M 0,24 Q -2,4 0,-10" fill="none" stroke={color} strokeWidth="5" strokeLinecap="round" />
    {/* Iconic fenestrated Monstera silhouette */}
    <path
      d="
        M 0,-6
        C -26,-2 -58,-12 -74,-34
        C -62,-42 -42,-44 -28,-46
        C -48,-52 -74,-58 -84,-78
        C -68,-88 -46,-88 -30,-88
        C -52,-96 -74,-108 -78,-128
        C -60,-138 -36,-134 -22,-130
        C -40,-142 -54,-158 -48,-176
        C -30,-184 -10,-196 0,-210
        C 10,-196 30,-184 48,-176
        C 54,-158 40,-142 22,-130
        C 36,-134 60,-138 78,-128
        C 74,-108 52,-96 30,-88
        C 46,-88 68,-88 84,-78
        C 74,-58 48,-52 28,-46
        C 42,-44 62,-42 74,-34
        C 58,-12 26,-2 0,-6 Z
      "
      fill={color}
    />
    {/* Crisp botanical veins */}
    <path
      d="
        M 0,-8 L 0,-198
        M 0,-36 Q -28,-38 -58,-34
        M 0,-72 Q -34,-74 -68,-74
        M 0,-112 Q -30,-116 -64,-122
        M 0,-152 Q -20,-158 -40,-168
        M 0,-36 Q 28,-38 58,-34
        M 0,-72 Q 34,-74 68,-74
        M 0,-112 Q 30,-116 64,-122
        M 0,-152 Q 20,-158 40,-168
      "
      fill="none"
      stroke={veinColor}
      strokeWidth="2.1"
      strokeLinecap="round"
      opacity="0.58"
    />
  </g>
);

interface BananaLeafProps {
  x: number;
  y: number;
  scale?: number;
  rotate?: number;
  color: string;
  ribColor: string;
}

const BananaLeaf: React.FC<BananaLeafProps> = ({
  x,
  y,
  scale = 1,
  rotate = 0,
  color,
  ribColor,
}) => (
  <g transform={`translate(${x} ${y}) rotate(${rotate}) scale(${scale})`}>
    <path
      d="
        M 0,0
        C -34,-26 -54,-74 -48,-132
        C -42,-176 -18,-204 0,-220
        C 18,-204 42,-176 48,-132
        C 54,-74 34,-26 0,0 Z
      "
      fill={color}
    />
    {/* Subtle edge notch for organic tropical feel */}
    <path d="M 46,-110 L 22,-98 L 47,-100 Z" fill="#F7F4EC" opacity="0.88" />
    {/* Midrib & parallel diagonal veins */}
    <path
      d="M 0,8 Q 2,-104 0,-212"
      fill="none"
      stroke={ribColor}
      strokeWidth="3.2"
      strokeLinecap="round"
      opacity="0.72"
    />
    {[-38, -68, -98, -128, -158, -184].map((vy, i) => {
      const span = 38 - Math.abs(i - 2) * 5;
      return (
        <React.Fragment key={vy}>
          <path
            d={`M 0,${vy} Q ${-span * 0.5},${vy - 8} ${-span},${vy - 18}`}
            fill="none"
            stroke={ribColor}
            strokeWidth="1.4"
            strokeLinecap="round"
            opacity="0.45"
          />
          <path
            d={`M 0,${vy} Q ${span * 0.5},${vy - 8} ${span},${vy - 18}`}
            fill="none"
            stroke={ribColor}
            strokeWidth="1.4"
            strokeLinecap="round"
            opacity="0.45"
          />
        </React.Fragment>
      );
    })}
  </g>
);

export const BotanicalCorners: React.FC = () => (
  <div className="login-botanicals" aria-hidden="true">
    {/* Top-Right Botanical Cluster */}
    <svg
      className="login-botanical login-botanical--tr"
      viewBox="0 0 420 360"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      {/* Back pale sage palm frond */}
      <g className="botanical-sway botanical-sway--slow" style={{ transformOrigin: '396px 14px' }}>
        <PalmFrond x={386} y={24} scale={1.12} rotate={-136} color="#9FD0BD" />
      </g>

      {/* Mid emerald palm frond */}
      <g className="botanical-sway botanical-sway--med" style={{ transformOrigin: '404px 28px' }}>
        <PalmFrond x={402} y={36} scale={0.96} rotate={-106} color="#287C5D" />
      </g>

      {/* Broad emerald banana leaf reaching down-right */}
      <g className="botanical-sway botanical-sway--alt" style={{ transformOrigin: '412px 92px' }}>
        <BananaLeaf x={410} y={96} scale={0.95} rotate={-158} color="#1E7B5A" ribColor="#BCE3D3" />
      </g>

      {/* Deep forest Monstera leaf */}
      <g className="botanical-sway botanical-sway--gentle" style={{ transformOrigin: '364px 4px' }}>
        <MonsteraLeaf x={360} y={14} scale={0.9} rotate={-146} color="#0F5142" veinColor="#398C77" />
      </g>

      {/* Radiant golden-yellow hibiscus */}
      <g className="botanical-sway botanical-sway--bloom" style={{ transformOrigin: '364px 40px' }}>
        <HibiscusFlower x={312} y={118} scale={0.84} rotate={24} variant="yellow" stamenAngle={-135} />
      </g>

      {/* Blush-pink blossoms tucked near upper edge */}
      <g className="botanical-sway botanical-sway--bloom-alt" style={{ transformOrigin: '295px 10px' }}>
        <HibiscusFlower x={228} y={54} scale={0.54} rotate={-18} variant="pink" stamenAngle={140} />
        <HibiscusFlower x={274} y={32} scale={0.42} rotate={34} variant="pink" stamenAngle={165} />
      </g>

      {/* Soft cream-white blossom near right margin */}
      <g className="botanical-sway botanical-sway--med" style={{ transformOrigin: '400px 180px' }}>
        <HibiscusFlower x={378} y={208} scale={0.58} rotate={-42} variant="cream" stamenAngle={-110} />
      </g>
    </svg>

    {/* Bottom-Left Botanical Cluster */}
    <svg
      className="login-botanical login-botanical--bl"
      viewBox="0 0 420 360"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      {/* Back pale sage palm frond rising upward */}
      <g className="botanical-sway botanical-sway--slow" style={{ transformOrigin: '24px 346px' }}>
        <PalmFrond x={34} y={342} scale={1.15} rotate={26} color="#9FD0BD" />
      </g>

      {/* Lower emerald palm frond fanning rightward */}
      <g className="botanical-sway botanical-sway--med" style={{ transformOrigin: '20px 350px' }}>
        <PalmFrond x={24} y={348} scale={0.98} rotate={68} color="#26795A" flipX />
      </g>

      {/* Broad emerald banana leaf curving up-left */}
      <g className="botanical-sway botanical-sway--alt" style={{ transformOrigin: '10px 280px' }}>
        <BananaLeaf x={14} y={276} scale={0.96} rotate={18} color="#1E7B5A" ribColor="#BCE3D3" />
      </g>

      {/* Deep forest Monstera leaf */}
      <g className="botanical-sway botanical-sway--gentle" style={{ transformOrigin: '54px 356px' }}>
        <MonsteraLeaf x={64} y={352} scale={0.94} rotate={38} color="#0F5142" veinColor="#398C77" />
      </g>

      {/* Radiant golden-yellow hibiscus */}
      <g className="botanical-sway botanical-sway--bloom" style={{ transformOrigin: '60px 320px' }}>
        <HibiscusFlower x={122} y={248} scale={0.86} rotate={-16} variant="yellow" stamenAngle={36} />
      </g>

      {/* Creamy-white hibiscus near lower right of cluster */}
      <g className="botanical-sway botanical-sway--bloom-alt" style={{ transformOrigin: '150px 350px' }}>
        <HibiscusFlower x={202} y={316} scale={0.62} rotate={14} variant="cream" stamenAngle={22} />
      </g>

      {/* Petite blush-pink blossom near left edge */}
      <g className="botanical-sway botanical-sway--med" style={{ transformOrigin: '20px 180px' }}>
        <HibiscusFlower x={44} y={154} scale={0.5} rotate={28} variant="pink" stamenAngle={48} />
      </g>
    </svg>
  </div>
);
