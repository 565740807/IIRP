import { cn } from "@/lib/utils"

/** A placeholder in the shape of what is loading, with a light sweeping across it (index.css). */
function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      className={cn("skeleton rounded-md", className)}
      {...props}
    />
  )
}

export { Skeleton }
