import { Navigate, Route, Routes } from 'react-router-dom'
import BottomNav from './components/BottomNav'
import Builder from './pages/Builder'
import Closet from './pages/Closet'
import Login from './pages/Login'
import Outfits from './pages/Outfits'
import Persons from './pages/Persons'
import Triage from './pages/Triage'
import { SessionProvider, useSession } from './session'

function Shell() {
  const { user, loading } = useSession()

  if (loading) {
    return (
      <div className="empty">
        <div className="spinner" style={{ margin: '0 auto' }} />
      </div>
    )
  }

  if (!user) return <Login />

  return (
    <div className="app">
      <BottomNav />
      <main className="main">
        <Routes>
          <Route path="/" element={<Closet />} />
          <Route path="/triage" element={<Triage />} />
          <Route path="/build" element={<Builder />} />
          <Route path="/outfits" element={<Outfits />} />
          <Route path="/me" element={<Persons />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  )
}

export default function App() {
  return (
    <SessionProvider>
      <Shell />
    </SessionProvider>
  )
}
