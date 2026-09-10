import { NavLink } from 'react-router-dom'

/** Thumb-reachable tab bar on phones; a top bar from `md` up (see app.css). */
export default function BottomNav() {
  return (
    <nav className="bottom-nav">
      <NavLink to="/" end>
        <Icon path="M3 10.5 12 3l9 7.5M5 9.5V21h14V9.5" />
        Closet
      </NavLink>
      <NavLink to="/build">
        <Icon path="M4 7h16M4 12h16M4 17h10" />
        Build
      </NavLink>
      <NavLink to="/outfits">
        <Icon path="M12 5.5a1.8 1.8 0 1 1 1.8 1.8c-1 0-1.8.8-1.8 1.8M12 9.1 4.2 15c-.9.7-.4 2.1.7 2.1h14.2c1.1 0 1.6-1.4.7-2.1L12 9.1Z" />
        Outfits
      </NavLink>
      <NavLink to="/me">
        <Icon path="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4 21a8 8 0 0 1 16 0" />
        Me
      </NavLink>
    </nav>
  )
}

function Icon({ path }: { path: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={path} />
    </svg>
  )
}
