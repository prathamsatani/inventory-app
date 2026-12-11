// Hand-written from backend/API.md. Money is a decimal string; dates are ISO strings.
export type Money = string;
export type UserRef = { id: number; name: string };
export type Page<T> = { items: T[]; total: number };

export type AccountStatus = "pending" | "active" | "denied" | "deactivated";
export type Me = {
  id: number;
  email: string | null; // null: WhatsApp-only member
  phone_number: string | null; // E.164
  fname: string;
  lname: string;
  contact_number: string | null;
  region: string | null;
  status: AccountStatus;
  is_active: boolean;
  created_at: string;
  role: { id: number; name: string };
  permissions: string[];
  cart_label: string | null;
};

export type Vendor = {
  id: number;
  name: string;
  contact_email: string | null;
  phone: string | null;
  website: string | null;
  notes: string | null;
  is_active: boolean;
  owner: UserRef | null;
};
/** The cart a product goes to (FR-OWN-10); null when its vendor has no owner. */
export type ProductCart = { owner: UserRef; title: string; open_cart_id: number | null };
export type Product = {
  id: number;
  name: string;
  price: Money;
  weight: string | null;
  url: string | null;
  sku: string | null;
  is_active: boolean;
  vendor: { id: number; name: string };
  cart: ProductCart | null;
};

export type RequestFields = {
  req_name: string;
  req_description: string | null;
  req_brand: string | null;
  req_url: string | null;
  req_vendor_id: number | null;
  req_estimated_price: Money | null;
  req_notes: string | null;
};
export type CartItem = {
  id: number;
  product: { id: number; name: string; price: Money };
  quantity: number;
  subtotal: Money;
  owner: UserRef;
  can_edit: boolean;
  added_at: string;
  request: RequestFields | null;
};
export type ItemRequest = RequestFields & {
  id: number;
  quantity: number;
  owner: UserRef;
  can_edit: boolean;
  added_at: string;
  detail_score: number;
};
export type CartVendorGroup = {
  vendor: { id: number; name: string };
  subtotal: Money;
  items: CartItem[];
};
export type CartView = {
  id: number;
  title: string | null;
  target_date: string | null;
  status: "open" | "ordered" | "cancelled";
  owner: UserRef;
  created_by: UserRef;
  created_at: string;
  ordered_by: UserRef | null;
  ordered_at: string | null;
  vendors: CartVendorGroup[];
  pending_requests: ItemRequest[];
  totals: { items: number; estimated_cost: Money };
};
export type CartRef = { id: number; title: string | null; owner: UserRef };
export type CartListItem = {
  id: number;
  title: string | null;
  owner: UserRef;
  status: string;
  created_at: string;
  ordered_at: string | null;
  ordered_by: UserRef | null;
  item_count: number;
  total_cost: Money;
};
export type Summary = {
  cart_id: number;
  status: string;
  ordered_at: string | null;
  vendors: {
    vendor: { id: number; name: string };
    subtotal: Money;
    lines: {
      product_id: number;
      product_name: string;
      quantity: number;
      unit_price: Money;
      subtotal: Money;
    }[];
  }[];
  grand_total: Money;
};
export type VendorNote = {
  id: number;
  vendor_id: number;
  vendor_order_ref: string | null;
  note: string | null;
  created_by: UserRef;
  created_at: string;
};
export type MyHistoryRow = {
  cart: { id: number; title: string | null; ordered_at: string | null };
  product_name: string;
  vendor_name: string;
  quantity: number;
  unit_price: Money;
  subtotal: Money;
};
export type AppNotification = {
  id: number;
  type: string;
  message: string;
  entity_type: string | null;
  entity_id: number | null;
  created_at: string;
  read_at: string | null;
  channel_status: "pending" | "sending" | "sent" | "delivered" | "read" | "failed" | "skipped";
  data: Record<string, unknown> | null;
};

// --- Admin / Superadmin ---
export type Override = { permission: string; allow: boolean };
export type UserAdmin = Omit<Me, "permissions">;
export type UserDetail = Me & { overrides: Override[] };
export type JoinRequest = {
  id: number;
  fname: string;
  lname: string;
  phone_number: string | null;
  status: "pending" | "denied";
  requested_at: string;
};
export type Role = {
  id: number;
  name: string;
  parent_id: number | null;
  permissions: string[];
  effective_permissions: string[];
};
export type Permission = { id: number; name: string };
export type AuditEntry = {
  id: number;
  actor: UserRef | null;
  action: string;
  entity_type: string;
  entity_id: number | null;
  before: unknown;
  after: unknown;
  ip: string | null;
  created_at: string;
};
export type ImportResult = { created: number; updated: number; errors: { row: number; message: string }[] };
export type TrendRow = {
  bucket: string;
  label: string;
  spend: Money;
  quantity: number;
  distinct_products: number;
  distinct_contributors: number;
};
export type TopProductRow = { product_id: number; product_name: string; quantity: number; spend: Money };
export type VendorSpendRow = { vendor_id: number; vendor_name: string; spend: Money; quantity: number };
export type BasketRow = {
  a: { id: number; name: string };
  b: { id: number; name: string };
  support: number;
  confidence: number;
  lift: number;
};
export type OwnerSpendRow = { owner: UserRef; spend: Money; quantity: number; carts: number };
export type ParticipationRow = { user: UserRef; carts: number; items: number };
export type SuggestionRow = { product_id: number; product_name: string; vendor_name: string; carts_ordered_in: number };
