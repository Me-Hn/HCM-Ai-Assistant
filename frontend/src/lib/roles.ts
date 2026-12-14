export type Role = "employee" | "credit_manager" | "product_owner";
export type PagePath =
  "/companies" | "/credits" | "/usage" | "/policies" | "/chat" | "/settings" | "/owner/usage" | "/owner/settings" | "/owner/credits";

export const roleLabels: Record<Role, string> = {
  employee: "Employee",
  credit_manager: "Credit Manager",
  product_owner: "Product Owner",
};

// Mirrors dashboard/main.py route checks, including the settings placeholder.
export const allowedPages: Record<Role, PagePath[]> = {
  employee: ["/credits", "/chat", "/settings"],
  credit_manager: ["/credits", "/usage", "/policies", "/chat", "/settings"],
  product_owner: ["/companies", "/owner/credits", "/owner/usage", "/owner/settings", "/policies", "/chat"],
};

export const pageTitles: Record<PagePath, string> = {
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
