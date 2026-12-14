export type Role = "employee" | "credit_manager" | "product_owner";
export type PagePath =
  "/overview" | "/companies" | "/credits" | "/usage" | "/policies" | "/chat" | "/settings" | "/owner/usage" | "/owner/settings" | "/owner/credits";

export const roleLabels: Record<Role, string> = {
  employee: "Employee",
  credit_manager: "Admin company",
  product_owner: "Product Owner",
};

// Mirrors dashboard/main.py route checks, including the settings placeholder.
export const allowedPages: Record<Role, PagePath[]> = {
  employee: ["/overview", "/credits", "/chat", "/settings"],
  credit_manager: ["/overview", "/credits", "/usage", "/policies", "/chat", "/settings"],
  product_owner: ["/overview", "/companies", "/owner/credits", "/owner/usage", "/owner/settings", "/policies", "/chat"],
};

export const pageTitles: Record<PagePath, string> = {
  "/overview": "Overview",
  "/companies": "Companies",
  "/credits": "My Credits",
  "/usage": "Credit usage",
  "/policies": "Policies",
  "/chat": "Chat",
  "/settings": "Admin Settings",
  "/owner/usage": "Model usage",
  "/owner/credits": "Credit history",
  "/owner/settings": "Model settings",
};
