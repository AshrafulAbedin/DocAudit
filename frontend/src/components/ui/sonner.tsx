"use client"

import { useTheme } from "next-themes"
import { Toaster as Sonner, type ToasterProps } from "sonner"
import { CircleCheckIcon, InfoIcon, TriangleAlertIcon, OctagonXIcon, Loader2Icon } from "lucide-react"

const Toaster = ({ ...props }: ToasterProps) => {
  const { theme = "system" } = useTheme()

  return (
    <Sonner
      theme={theme as ToasterProps["theme"]}
      className="toaster group"
      icons={{
        success: <CircleCheckIcon className="size-4 text-success" strokeWidth={1.75} />,
        info: <InfoIcon className="size-4 text-info" strokeWidth={1.75} />,
        warning: <TriangleAlertIcon className="size-4 text-warning" strokeWidth={1.75} />,
        error: <OctagonXIcon className="size-4 text-danger" strokeWidth={1.75} />,
        loading: <Loader2Icon className="size-4 animate-spin" strokeWidth={1.75} />,
      }}
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
          "--border-radius": "1.125rem",
        } as React.CSSProperties
      }
      toastOptions={{
        classNames: {
          toast: "cn-toast !shadow-md !text-sm !font-sans",
        },
      }}
      {...props}
    />
  )
}

export { Toaster }
