export type Category = 'top' | 'bottom' | 'shoes' | 'hat'
export type ItemStatus = 'draft' | 'processing' | 'ready' | 'failed'

export interface Item {
  id: string
  status: ItemStatus
  category: Category | null
  name: string | null
  name_source: 'auto' | 'user'
  brand: string | null
  color: string | null
  dominant_hex: string | null
  notes: string | null
  bg_method: string | null
  error: string | null
  width: number | null
  height: number | null
  created_at: string
}

export interface User {
  id: string
  email: string
}

export const CATEGORY_ORDER: Category[] = ['hat', 'top', 'bottom', 'shoes']

export const CATEGORY_LABELS: Record<Category, string> = {
  hat: 'Hat',
  top: 'Top',
  bottom: 'Bottom',
  shoes: 'Shoes',
}

export interface Point { x: number; y: number }

export interface Person {
  id: string
  name: string
  is_default: boolean
  anchors: Record<string, Point> | null
  width: number | null
  height: number | null
  created_at: string
}

export interface OutfitItem {
  item_id: string
  z_index?: number | null
  x?: number | null
  y?: number | null
  scale?: number | null
  rotation?: number | null
}

/** The body both POST /api/outfits and PUT /api/outfits/{id} take. */
export interface OutfitBody {
  name: string
  person_photo_id?: string | null
  items: OutfitItem[]
}

export interface Outfit {
  id: string
  name: string
  person_photo_id: string | null
  items: OutfitItem[]
  created_at: string
  updated_at: string
}

export interface LayoutRules {
  canvas: { width: number; height: number }
  categories: {
    slug: Category
    label: string
    order: number
    band: { x0: number; y0: number; x1: number; y1: number; z: number }
  }[]
}

/** Body points, in the order the anchor editor asks for them. */
export const ANCHOR_KEYS = [
  'head_top',
  'shoulder_l',
  'shoulder_r',
  'chest',
  'waist',
  'hips',
  'knee_l',
  'knee_r',
  'ankle_l',
  'ankle_r',
] as const

export const ANCHOR_LABELS: Record<string, string> = {
  head_top: 'Top of head',
  shoulder_l: 'Left shoulder',
  shoulder_r: 'Right shoulder',
  chest: 'Chest',
  waist: 'Waist',
  hips: 'Hips',
  knee_l: 'Left knee',
  knee_r: 'Right knee',
  ankle_l: 'Left ankle',
  ankle_r: 'Right ankle',
}

/** The subset the server needs before it can render a try-on. */
export const REQUIRED_ANCHORS = ['head_top', 'shoulder_l', 'shoulder_r', 'waist', 'hips']
