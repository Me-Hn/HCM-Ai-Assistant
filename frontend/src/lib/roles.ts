export type Role = "employee" | "credit_manager" | "product_owner";
export type PagePath =
  | "/companies"
  | "/credits"
  | "/employees/search"
  | "/employees/register"
  | "/employees/deactivate"
  | "/policies"
  | "/chat"
  | "/settings"
  | "/owner/settings"
  | "/owner/credits";

export const roleLabels: Record<Role, string> = {
  employee: "Employee",
  credit_manager: "Admin Company",
  product_owner: "Product Owner",
};

// Mirrors dashboard/main.py route checks, including the settings placeholder.
export const allowedPages: Record<Role, PagePath[]> = {
  employee: ["/credits", "/chat", "/settings"],
  credit_manager: [
    "/credits",
    "/employees/search",
    "/employees/register",
    "/employees/deactivate",
    "/policies",
    "/chat",
    "/settings",
  ],
  product_owner: [
    "/companies",
    "/credits",
    "/owner/credits",
    "/owner/settings",
    "/policies",
    "/chat",
  ],
};

export const pageTitles: Record<PagePath, string> = {
  "/companies": "Companies",
  "/credits": "My Credits",
  "/employees/search": "Search Employee",
  "/employees/register": "Register Employee",
  "/employees/deactivate": "Deactivate Employee",
  "/policies": "Policies",
  "/chat": "Chat",
  "/settings": "Admin Settings",
  "/owner/credits": "Manage Credits",
  "/owner/settings": "Model settings",
};
