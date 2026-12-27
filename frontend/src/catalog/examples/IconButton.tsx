import { useState } from "react";
import { Link } from "react-router-dom";
import { Bell, ListChecks, ListFilter, Settings, Star } from "lucide-react";
import { IconButton } from "@/components/ui/icon-button";
import { Case, useText } from "../Case";

export default function IconButtonExample() {
  const say = useText("IconButton");
  const [starred, setStarred] = useState(true);
  return (
    <>
      <Case name={say("plain")}>
        <IconButton label={say("filter")}><ListFilter /></IconButton>
        <IconButton label={say("news")} mark><Bell /></IconButton>
        <IconButton label={say("tasks")} count={12}><ListChecks /></IconButton>
        <IconButton label={say("star")} pressed={starred} onClick={() => setStarred(!starred)}>
          <Star className={starred ? "fill-current" : undefined} />
        </IconButton>
      </Case>
      <Case name={say("disabled")}><IconButton disabled label={say("filter")}><ListFilter /></IconButton></Case>
      <Case name={say("link")}>
        <IconButton asChild label={say("settings")}><Link to="/data"><Settings /></Link></IconButton>
      </Case>
    </>
  );
}
