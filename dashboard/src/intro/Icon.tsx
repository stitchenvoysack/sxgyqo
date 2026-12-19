// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
const paths = {
  arrow: "M4 12h16m-7-7 7 7-7 7",
  down: "M12 4v16m-7-7 7 7 7-7",
  back: "M20 12H4m7 7-7-7 7-7",
  external: "M5 19 19 5M6 5h13v13",
  close: "m6 6 12 12M18 6 6 18",
  menu: "M3 6h18M3 12h18M3 18h18",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4",
  moon: "M21 13a9 9 0 1 1-10-10 7.5 7.5 0 0 0 10 10Z",
  copy: "M8 8h13v13H8zM16 5V3H3v13h2",
  check: "m4 13 5 5L20 6",
  cursor: "M4 3 20 11 13 13 11 20Z",
  bank: "m2 9 10-6 10 6zM5 12v6m7-6v6m7-6v6M2 21h20",
};

export function Icon({ name, size = 18 }: { name: keyof typeof paths; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={paths[name]} />
  </svg>;
}
