package main

import (
	"bufio"
	"bytes"
	"compress/gzip"
	"encoding/json"
	"flag"
	"fmt"
	"html"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"runtime/pprof"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"
	"unicode/utf8"
)

var (
	families       = []string{"items", "specimens", "species", "articles"}
	familyLabels   = map[string]string{"items": "Items", "specimens": "Specimens", "species": "Species", "articles": "Articles"}
	familyTemplate = map[string]string{"items": "templates/record.html", "specimens": "templates/record.html", "species": "templates/record.html", "articles": "templates/record.html"}
	tagRE          = regexp.MustCompile(`(?is)<[^>]*>`)
	scriptRE       = regexp.MustCompile(`(?is)<(script|style)[^>]*>.*?</(script|style)\s*>`)
	hrefRE         = regexp.MustCompile(`(?is)\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))`)
)

type Options struct {
	root, raw, mode string
	workers         int
	changed         multiFlag
}

type multiFlag []string

func (m *multiFlag) String() string     { return strings.Join(*m, ",") }
func (m *multiFlag) Set(v string) error { *m = append(*m, v); return nil }

func asMap(v any) map[string]any {
	m, _ := v.(map[string]any)
	return m
}

func asSlice(v any) []any {
	a, _ := v.([]any)
	return a
}

func vals(v any) []any {
	if v == nil {
		return nil
	}
	if a, ok := v.([]any); ok {
		return a
	}
	return []any{v}
}

func isEmpty(v any) bool {
	switch x := v.(type) {
	case nil:
		return true
	case string:
		return strings.TrimSpace(x) == ""
	case []any:
		return len(x) == 0
	case map[string]any:
		return len(x) == 0
	}
	return false
}

func stripTags(s string) string {
	s = scriptRE.ReplaceAllString(s, " ")
	s = tagRE.ReplaceAllString(s, " ")
	return strings.Join(strings.Fields(html.UnescapeString(s)), " ")
}

func cleanString(s string) string {
	if s == "" {
		return ""
	}
	if strings.Contains(s, "<") {
		return stripTags(s)
	}
	if strings.Contains(s, "&") {
		s = html.UnescapeString(s)
	}
	if !strings.ContainsAny(s, "\n\r\t\v\f") && !strings.Contains(s, "  ") && strings.TrimSpace(s) == s {
		nonASCII := false
		for i := 0; i < len(s); i++ {
			if s[i] >= 0x80 {
				nonASCII = true
				break
			}
		}
		if !nonASCII || strings.IndexFunc(s, func(r rune) bool { return r != ' ' && unicode.IsSpace(r) }) < 0 {
			return s
		}
	}
	return strings.Join(strings.Fields(s), " ")
}

func clean(v any) string {
	switch x := v.(type) {
	case nil:
		return ""
	case string:
		return cleanString(x)
	case []any:
		parts := make([]string, 0, len(x))
		for _, y := range x {
			if z := clean(y); z != "" {
				parts = append(parts, z)
			}
		}
		return strings.Join(parts, "; ")
	case map[string]any:
		for _, k := range []string{"name", "title", "fullName", "value", "text"} {
			if z := clean(x[k]); z != "" {
				return z
			}
		}
		return ""
	case bool:
		if x {
			return "Yes"
		}
		return "No"
	case float64:
		if x == float64(int64(x)) {
			return strconv.FormatInt(int64(x), 10)
		}
		return strconv.FormatFloat(x, 'f', -1, 64)
	case json.Number:
		return string(x)
	default:
		return strings.Join(strings.Fields(fmt.Sprint(x)), " ")
	}
}

func str(m map[string]any, key string) string {
	if m == nil {
		return ""
	}
	return clean(m[key])
}

func scalar(v any) string {
	switch x := v.(type) {
	case nil:
		return ""
	case map[string]any:
		return ""
	case []any:
		return clean(x)
	default:
		return clean(v)
	}
}

func listStrings(v any) []string {
	out := []string{}
	for _, y := range vals(v) {
		if z := clean(y); z != "" {
			out = append(out, z)
		}
	}
	return out
}

func writeEscapedText(b *strings.Builder, s string) {
	if s == "" {
		return
	}
	b.WriteString(html.EscapeString(html.UnescapeString(s)))
}

func sanitizeMarkup(s string, allowed map[string]bool, links bool) string {
	if s == "" {
		return ""
	}
	s = scriptRE.ReplaceAllString(s, "")
	var b strings.Builder
	last := 0
	for _, loc := range tagRE.FindAllStringIndex(s, -1) {
		writeEscapedText(&b, s[last:loc[0]])
		raw := strings.TrimSpace(s[loc[0]:loc[1]])
		last = loc[1]
		if strings.HasPrefix(raw, "<!") || strings.HasPrefix(raw, "<?") {
			continue
		}
		closing := strings.HasPrefix(raw, "</")
		body := raw
		if closing {
			body = strings.TrimPrefix(raw, "</")
		} else {
			body = strings.TrimPrefix(raw, "<")
		}
		body = strings.TrimPrefix(body, "/")
		body = strings.TrimSpace(body)
		nameEnd := 0
		for nameEnd < len(body) {
			c := body[nameEnd]
			if (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') {
				nameEnd++
			} else {
				break
			}
		}
		name := strings.ToLower(body[:nameEnd])
		if !allowed[name] {
			continue
		}
		if closing {
			if name != "br" && name != "hr" && name != "img" {
				b.WriteString("</" + name + ">")
			}
			continue
		}
		switch name {
		case "br", "hr":
			b.WriteString("<" + name + ">")
		case "a":
			if links {
				m := hrefRE.FindStringSubmatch(raw)
				href := ""
				if len(m) > 1 {
					for _, g := range m[1:] {
						if g != "" {
							href = strings.TrimSpace(html.UnescapeString(g))
							break
						}
					}
				}
				low := strings.ToLower(href)
				if strings.HasPrefix(low, "http://") || strings.HasPrefix(low, "https://") || strings.HasPrefix(low, "mailto:") || strings.HasPrefix(href, "/") {
					b.WriteString(`<a href="` + html.EscapeString(href) + `" rel="nofollow noreferrer">`)
				}
			}
		default:
			b.WriteString("<" + name + ">")
		}
	}
	writeEscapedText(&b, s[last:])
	return b.String()
}

var inlineAllowed = map[string]bool{"em": true, "i": true, "sub": true, "sup": true, "b": true, "strong": true}
var richAllowed = map[string]bool{
	"p": true, "br": true, "div": true, "span": true, "a": true, "b": true, "strong": true,
	"i": true, "em": true, "ul": true, "ol": true, "li": true, "h2": true, "h3": true,
	"h4": true, "h5": true, "h6": true, "blockquote": true, "sub": true, "sup": true,
	"table": true, "thead": true, "tbody": true, "tr": true, "td": true, "th": true,
	"caption": true, "code": true, "pre": true, "hr": true, "dl": true, "dt": true,
	"dd": true, "figure": true, "figcaption": true, "small": true,
}

func inlineHTML(s string) string { return sanitizeMarkup(s, inlineAllowed, false) }
func richHTML(s string) string   { return sanitizeMarkup(s, richAllowed, true) }

func truncRunes(s string, n int) string {
	if n <= 0 || utf8.RuneCountInString(s) <= n {
		return s
	}
	r := []rune(s)
	return strings.TrimSpace(string(r[:n-1])) + "…"
}

func licenceMap(v any) map[string]any {
	m := asMap(v)
	return map[string]any{"name": str(m, "name"), "short": str(m, "shortName"), "uri": str(m, "uri")}
}

func cleanMedia(v any) []any {
	out := []any{}
	for _, raw := range vals(v) {
		m := asMap(raw)
		if m == nil {
			continue
		}
		row := map[string]any{
			"type": str(m, "type"), "id": str(m, "id"), "caption": str(m, "caption"),
			"alt": str(m, "alternativeText"), "creators": listStrings(m["creators"]),
			"sources": listStrings(m["sources"]), "credit": str(m, "credit"),
			"rights": str(m, "rightsStatement"), "licence": licenceMap(m["licence"]),
			"width": int64(0), "height": int64(0), "link": "",
		}
		if big := asMap(m["large"]); big != nil {
			if w, ok := big["width"].(float64); ok {
				row["width"] = int64(w)
			}
			if h, ok := big["height"].(float64); ok {
				row["height"] = int64(h)
			}
		}
		if typ := str(m, "type"); (typ == "uri" || typ == "link") && str(m, "uri") != "" {
			row["link"] = str(m, "uri")
		}
		if str(m, "caption") == "" && str(m, "alternativeText") == "" && str(m, "rights") == "" && len(listStrings(m["creators"])) == 0 {
			if row["width"] == nil && row["link"] == nil {
				continue
			}
		}
		out = append(out, row)
	}
	return out
}

func int64Val(v any) int64 {
	switch x := v.(type) {
	case int64:
		return x
	case int:
		return int64(x)
	case float64:
		return int64(x)
	case json.Number:
		n, _ := x.Int64()
		return n
	}
	return 0
}

func mediaRows(v any) []any {
	out := []any{}
	for _, raw := range vals(v) {
		m := asMap(raw)
		if m == nil {
			continue
		}
		parts := []string{}
		addPart := func(label, val string) {
			if strings.TrimSpace(val) != "" {
				if label != "" {
					parts = append(parts, label+": "+val)
				} else {
					parts = append(parts, val)
				}
			}
		}
		addPart("Type", str(m, "type"))
		addPart("Media identifier", str(m, "id"))
		addPart("", str(m, "caption"))
		addPart("Alternative text", str(m, "alt"))
		addPart("Creator", strings.Join(listStrings(m["creators"]), "; "))
		addPart("Source", strings.Join(listStrings(m["sources"]), "; "))
		addPart("Rights statement", str(m, "rights"))
		if lic := asMap(m["licence"]); lic != nil {
			addPart("Licence", str(lic, "name"))
		}
		if w, h := int64Val(m["width"]), int64Val(m["height"]); w > 0 && h > 0 {
			parts = append(parts, fmt.Sprintf("%d × %d px", w, h))
		}
		link := ""
		if typ := str(m, "type"); typ == "uri" || typ == "link" {
			link = str(m, "link")
		}
		out = append(out, []string{strings.Join(parts, " · "), link})
	}
	return out
}

var labelOverrides = map[string]string{
	"isdFormat": "ISD format", "isdLanguage": "ISD language", "isdDescriptionOfContent": "ISD description of content", "isdPeopleDepicted": "ISD people depicted",
	"objectName": "Object name", "objectSummary": "Object summary", "physicalDescription": "Physical description", "registrationNumber": "Registration number",
	"collectionNames": "Collection", "collectingAreas": "Collecting area", "associations": "Association", "dimensions": "Dimensions", "relatedItemIds": "Related items",
	"relatedSpecimenIds": "Related specimens", "relatedArticleIds": "Related articles", "relatedSpeciesIds": "Related species",
	"firstPeoplesLocalities": "First Peoples localities", "firstPeoplesCulturalGroups": "First Peoples cultural groups", "firstPeoplesMedium": "First Peoples medium",
	"firstPeoplesDescription": "First Peoples description", "firstPeoplesLocalName": "First Peoples local name", "firstPeoplesPhotographer": "First Peoples photographer",
	"firstPeoplesAuthor": "First Peoples author", "firstPeoplesIllustrator": "First Peoples illustrator", "firstPeoplesMaker": "First Peoples maker",
	"firstPeoplesDate": "First Peoples date", "firstPeoplesCollector": "First Peoples collector", "firstPeoplesDateCollected": "First Peoples date collected",
	"firstPeoplesIndividualsIdentified": "First Peoples individuals identified", "firstPeoplesTitle": "First Peoples title", "firstPeoplesSheets": "First Peoples sheets",
	"firstPeoplesPages": "First Peoples pages", "firstPeoplesLetterTo": "First Peoples letter to", "firstPeoplesLetterFrom": "First Peoples letter from",
	"palaeontologyDateCollectedFrom": "Palaeontology date collected from", "palaeontologyDateCollectedTo": "Palaeontology date collected to",
	"tradeLiteratureNumberofPages": "Trade literature number of pages", "tradeLiteraturePageSizeFormat": "Trade literature page size / format",
	"tradeLiteratureCoverTitle": "Trade literature cover title", "tradeLiteraturePrimarySubject": "Trade literature primary subject",
	"tradeLiteraturePublicationDate": "Trade literature publication date", "tradeLiteratureIllustrationTypes": "Trade literature illustration types",
	"tradeLiteraturePrintingTypes": "Trade literature printing types", "tradeLiteraturePublicationTypes": "Trade literature publication types",
	"tradeLiteraturePrimaryRole": "Trade literature primary role", "tradeLiteraturePrimaryName": "Trade literature primary name",
	"audioVisualRecordingDetails": "Audio-visual recording details", "audioVisualContentSummaries": "Audio-visual content summaries",
	"numismaticsDenomination": "Numismatics denomination", "numismaticsDateIssued": "Numismatics date issued", "numismaticsSeries": "Numismatics series",
	"numismaticsMaterial": "Numismatics material", "numismaticsAxis": "Numismatics axis", "numismaticsEdgeDescription": "Numismatics edge description",
	"numismaticsObverseDescription": "Numismatics obverse description", "numismaticsReverseDescription": "Numismatics reverse description",
	"philatelyColour": "Philately colour", "philatelyDenomination": "Philately denomination", "philatelyImprint": "Philately imprint",
	"philatelyIssue": "Philately issue", "philatelyDateIssued": "Philately date issued", "philatelyForm": "Philately form",
	"philatelyOverprint": "Philately overprint", "philatelyGibbonsNumber": "Philately Gibbons number",
	"artworkMedium": "Artwork medium", "artworkTechnique": "Artwork technique", "artworkSupport": "Artwork support",
	"artworkPlateNumber": "Artwork plate number", "artworkDrawingNumber": "Artwork drawing number", "artworkState": "Artwork state",
	"artworkPublisher": "Artwork publisher", "artworkPrimaryInscriptions": "Artwork primary inscriptions",
	"artworkSecondaryInscriptions": "Artwork secondary inscriptions", "artworkTertiaryInscriptions": "Artwork tertiary inscriptions",
}

func humanLabel(key string) string {
	if v, ok := labelOverrides[key]; ok {
		return v
	}
	var out []rune
	runes := []rune(key)
	for i, r := range runes {
		if i > 0 && r >= 'A' && r <= 'Z' {
			prev := runes[i-1]
			nextLower := i+1 < len(runes) && runes[i+1] >= 'a' && runes[i+1] <= 'z'
			if (prev >= 'a' && prev <= 'z') || (prev >= 'A' && prev <= 'Z' && nextLower) {
				out = append(out, ' ')
			}
		}
		if i == 0 {
			r = []rune(strings.ToUpper(string(r)))[0]
		}
		out = append(out, r)
	}
	return strings.Join(strings.Fields(string(out)), " ")
}

var fieldKeyMu sync.Mutex
var fieldKeyCache = map[string][]string{}

func sortedRawKeys(fam string, m map[string]any) []string {
	fieldKeyMu.Lock()
	defer fieldKeyMu.Unlock()
	keys := fieldKeyCache[fam]
	if keys == nil || len(m) > len(keys) {
		keys = make([]string, 0, len(m))
		for k := range m {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		fieldKeyCache[fam] = keys
	}
	return keys
}

func fieldRows(fam string, m map[string]any, exclude map[string]bool, skipMaps bool) [][]string {
	keys := sortedRawKeys(fam, m)
	out := [][]string{}
	for _, k := range keys {
		if exclude[k] {
			continue
		}
		v := m[k]
		if isEmpty(v) {
			continue
		}
		if skipMaps {
			if _, ok := v.(map[string]any); ok {
				continue
			}
		}
		if _, ok := v.(map[string]any); ok {
			if s := clean(v); s == "" {
				continue
			}
		}
		val := scalar(v)
		if val == "" {
			continue
		}
		out = append(out, []string{humanLabel(k), val})
	}
	return out
}

func keyRows(m map[string]any, keys []string) [][]string {
	out := [][]string{}
	for _, k := range keys {
		if m == nil {
			break
		}
		val := clean(m[k])
		if val != "" {
			out = append(out, []string{humanLabel(k), val})
		}
	}
	return out
}

var taxRankOrder = []string{"kingdom", "phylum", "subphylum", "superclass", "class", "subclass", "superorder", "order", "suborder", "infraorder", "superfamily", "family", "subfamily", "genus", "subgenus", "species", "subspecies", "variety", "form", "author", "code"}

func taxonomyInfo(m map[string]any) (rows [][]string, name, common, author string) {
	t := asMap(m["taxonomy"])
	if t == nil {
		return nil, "", "", ""
	}
	keys := append([]string{}, taxRankOrder...)
	seen := map[string]bool{}
	for _, k := range keys {
		seen[k] = true
	}
	for k := range t {
		if !seen[k] && k != "taxonName" && k != "commonName" && k != "otherCommonNames" {
			keys = append(keys, k)
		}
	}
	for _, k := range keys {
		v := clean(t[k])
		if v != "" {
			rows = append(rows, []string{humanLabel(k), v})
		}
	}
	name = clean(t["taxonName"])
	common = clean(t["commonName"])
	author = clean(t["author"])
	return
}

func relatedRows(m map[string]any) [][]string {
	out := [][]string{}
	seen := map[string]bool{}
	add := func(v any, kind, label string) {
		ref := clean(v)
		if ref == "" {
			return
		}
		if !strings.Contains(ref, "/") {
			ref = kind + "/" + ref
		}
		if seen[ref] {
			return
		}
		seen[ref] = true
		out = append(out, []string{label + " " + strings.TrimPrefix(ref, kind+"/"), "/" + ref})
	}
	for _, k := range []struct{ key, kind, label string }{
		{"relatedItemIds", "items", "Item"}, {"relatedSpecimenIds", "specimens", "Specimen"},
		{"relatedSpeciesIds", "species", "Species"}, {"relatedArticleIds", "articles", "Article"},
		{"childArticleIds", "articles", "Child article"},
	} {
		for _, v := range vals(m[k.key]) {
			add(v, k.kind, k.label)
		}
	}
	if p := clean(m["parentArticleId"]); p != "" {
		add(p, "articles", "Parent article")
	}
	if p := clean(m["parentItemId"]); p != "" {
		add(p, "items", "Parent item")
	}
	return out
}

func recordID(m map[string]any, fam string) (string, string, bool) {
	raw := clean(m["id"])
	if raw == "" {
		return "", "", false
	}
	if !strings.Contains(raw, "/") {
		raw = fam + "/" + raw
	}
	parts := strings.SplitN(raw, "/", 2)
	if len(parts) != 2 || parts[1] == "" {
		return "", "", false
	}
	return parts[0] + "/" + parts[1], parts[1], true
}

func metaDescription(m map[string]any, fam string) string {
	var candidates []string
	switch fam {
	case "items":
		candidates = []string{"objectSummary", "isdDescriptionOfContent", "significance", "physicalDescription"}
	case "specimens":
		candidates = []string{"objectSummary", "isdDescriptionOfContent", "significance"}
	case "species":
		candidates = []string{"generalDescription", "habitat", "distribution", "biology", "fastFact"}
	case "articles":
		candidates = []string{"contentSummary", "content"}
	}
	for _, k := range candidates {
		if s := stripTags(str(m, k)); s != "" {
			return truncRunes(s, 180)
		}
	}
	base := "Museums Victoria Collections"
	if fam != "" {
		base += " " + strings.TrimSuffix(fam, "s") + " record"
	}
	return base + " from the public collection API."
}

func applyDefaults(ctx map[string]any, fam string) {
	scalars := []string{}
	arrays := []string{}
	switch fam {
	case "items":
		scalars = []string{"cat", "disc", "type", "reg", "object_name", "summary", "physical", "inscription", "significance", "isd_content", "acq", "ack", "location"}
		arrays = []string{"collections", "areas", "classifications", "keywords", "brands", "assoc", "dims", "related", "fields"}
	case "specimens":
		scalars = []string{"disc", "type", "reg", "scientific_group", "summary", "isd_content", "type_status", "count", "sex", "stage", "identified_by", "date_identified", "acq", "ack", "location", "tax_name", "common_name", "tax_author"}
		arrays = []string{"collections", "areas", "classifications", "keywords", "storages", "event", "site", "tax_ranks", "related", "fields"}
	case "species":
		scalars = []string{"cat", "disc", "type", "animal_type", "animal_sub_type", "endemicity", "fast_fact", "general_description", "biology", "habitat", "distribution", "hazards", "diet", "maximum_size", "commercial", "year_written", "tax_name", "common_name", "tax_author"}
		arrays = []string{"habitats", "authors", "depths", "water_column_locations", "colours", "conservation_statuses", "tax_ranks", "related", "fields"}
	case "articles":
		scalars = []string{"type", "year_written", "content_summary", "content_html"}
		arrays = []string{"types", "authors", "contributors", "keywords", "localities", "related", "fields"}
	}
	for _, k := range scalars {
		ctx[k] = ""
	}
	for _, k := range arrays {
		ctx[k] = []any{}
	}
}
func buildRecord(m map[string]any, fam, mode string) (map[string]any, map[string]any, error) {
	rid, num, ok := recordID(m, fam)
	if !ok {
		return nil, nil, fmt.Errorf("missing id")
	}
	display := str(m, "displayTitle")
	if display == "" {
		display = str(m, "title")
	}
	if display == "" {
		display = str(m, "objectName")
	}
	title := clean(display)
	if title == "" {
		title = familyLabels[fam] + " " + num
	}
	titleHTML := inlineHTML(display)
	if titleHTML == "" {
		titleHTML = html.EscapeString(title)
	}
	lic := licenceMap(m["licence"])
	lic["text"] = clean(lic["name"])
	ctx := map[string]any{
		"f": fam, "fl": familyLabels[fam], "id": rid, "num": num, "rid": rid,
		"url": "/" + rid, "t": title, "title_html": titleHTML, "m": metaDescription(m, fam),
		"licence": lic, "mod": str(m, "dateModified"), "media": cleanMedia(m["media"]),
	}
	if mode == "faithful" {
		applyDefaults(ctx, fam)
	}
	set := func(k string, v any) {
		if isEmpty(v) {
			return
		}
		ctx[k] = v
	}
	for _, pair := range []struct{ k, src string }{
		{"cat", "category"}, {"disc", "discipline"}, {"type", "type"}, {"reg", "registrationNumber"},
		{"object_name", "objectName"}, {"summary", "objectSummary"}, {"physical", "physicalDescription"},
		{"inscription", "inscription"}, {"significance", "significance"}, {"isd_content", "isdDescriptionOfContent"},
		{"acq", "acquisitionInformation"}, {"ack", "acknowledgement"}, {"location", "museumLocation"},
		{"type_status", "typeStatus"}, {"identified_by", "identifiedBy"}, {"date_identified", "dateIdentified"},
		{"qualifier", "qualifier"}, {"qualifier_rank", "qualifierRank"}, {"count", "numberOfSpecimens"},
		{"clutch", "clutchSize"}, {"sex", "sex"}, {"stage", "stageOrAge"},
		{"scientific_group", "scientificGroup"}, {"animal_type", "animalType"}, {"animal_sub_type", "animalSubType"},
		{"maximum_size", "maximumSize"}, {"diet", "diet"}, {"fast_fact", "fastFact"}, {"habitat", "habitat"},
		{"distribution", "distribution"}, {"biology", "biology"}, {"general_description", "generalDescription"},
		{"brief_id", "briefId"}, {"hazards", "hazards"}, {"endemicity", "endemicity"}, {"commercial", "commercial"},
		{"flight_start", "flightStart"}, {"flight_end", "flightEnd"}, {"year_written", "yearWritten"},
		{"content_summary", "contentSummary"}, {"web", "web"}, {"model_scale", "modelScale"}, {"shape", "shape"},
	} {
		if v := str(m, pair.src); v != "" {
			set(pair.k, v)
		}
	}
	for _, pair := range []struct{ k, src string }{
		{"collections", "collectionNames"}, {"areas", "collectingAreas"}, {"classifications", "classifications"},
		{"keywords", "keywords"}, {"habitats", "habitats"}, {"diet_categories", "dietCategories"},
		{"conservation_statuses", "conservationStatuses"}, {"where_to_look", "whereToLook"},
		{"when_active", "whenActive"}, {"plants", "plants"}, {"depths", "depths"},
		{"water_column_locations", "waterColumnLocations"}, {"colours", "colours"},
		{"localities", "localities"}, {"types", "types"}, {"related_item_ids", "relatedItemIds"},
	} {
		if a := listStrings(m[pair.src]); len(a) > 0 {
			set(pair.k, a)
		}
	}
	if assoc := vals(m["associations"]); len(assoc) > 0 {
		rows := [][]string{}
		for _, a := range assoc {
			am := asMap(a)
			if am == nil {
				continue
			}
			locParts := []string{}
			for _, k := range []string{"streetAddress", "locality", "region", "state", "country"} {
				if z := str(am, k); z != "" {
					locParts = append(locParts, z)
				}
			}
			rows = append(rows, []string{str(am, "type"), str(am, "name"), str(am, "date"), strings.Join(locParts, ", ")})
		}
		if len(rows) > 0 {
			set("assoc", rows)
		}
	}
	if dims := vals(m["dimensions"]); len(dims) > 0 {
		rows := [][]string{}
		for _, d := range dims {
			dm := asMap(d)
			if dm == nil {
				continue
			}
			rows = append(rows, []string{str(dm, "configuration"), str(dm, "dimensions"), str(dm, "comments")})
		}
		if len(rows) > 0 {
			set("dims", rows)
		}
	}
	if storages := vals(m["storages"]); len(storages) > 0 {
		rows := [][]string{}
		for _, s := range storages {
			sm := asMap(s)
			if sm == nil {
				continue
			}
			rows = append(rows, []string{str(sm, "nature"), str(sm, "form"), str(sm, "fixativeTreatment"), str(sm, "medium")})
		}
		if len(rows) > 0 {
			set("storages", rows)
		}
	}
	if ev := asMap(m["collectionEvent"]); ev != nil {
		rows := keyRows(ev, []string{"expeditionName", "collectionEventCode", "samplingMethod", "dateVisitedFrom", "dateVisitedTo", "depthTo", "depthFrom", "collectedBy"})
		if len(rows) > 0 {
			set("event", rows)
		}
	}
	if site := asMap(m["collectionSite"]); site != nil {
		rows := keyRows(site, []string{"siteCode", "ocean", "continent", "country", "state", "district", "town", "nearestNamedPlace", "preciseLocation", "minimumElevation", "maximumElevation", "latitudes", "longitudes", "geodeticDatum", "siteRadius", "georeferenceBy", "georeferenceDate", "georeferenceProtocol", "georeferenceSource", "geologyEra", "geologyPeriod", "geologyEpoch", "geologyStage", "geologyGroup", "geologyFormation", "geologyMember", "geologyRockType"})
		if len(rows) > 0 {
			set("site", rows)
		}
	}
	if fam == "items" || fam == "specimens" || fam == "species" || fam == "articles" {
		if rows, taxName, common, author := taxonomyInfo(m); len(rows) > 0 {
			set("tax_ranks", rows)
			set("tax_name", taxName)
			set("common_name", common)
			set("tax_author", author)
		}
	}
	if authors := vals(m["authors"]); len(authors) > 0 {
		rows := [][]string{}
		for _, a := range authors {
			am := asMap(a)
			if am == nil {
				if s := clean(a); s != "" {
					rows = append(rows, []string{s, ""})
				}
				continue
			}
			name := str(am, "fullName")
			if name == "" {
				name = strings.TrimSpace(str(am, "firstName") + " " + str(am, "lastName"))
			}
			rows = append(rows, []string{name, str(am, "biography")})
		}
		if len(rows) > 0 {
			set("authors", rows)
		}
	}
	if contributors := vals(m["contributors"]); len(contributors) > 0 {
		rows := [][]string{}
		for _, a := range contributors {
			am := asMap(a)
			if am == nil {
				continue
			}
			name := str(am, "fullName")
			if name == "" {
				name = strings.TrimSpace(str(am, "firstName") + " " + str(am, "lastName"))
			}
			rows = append(rows, []string{name, str(am, "role") + str(am, "biography")})
		}
		if len(rows) > 0 {
			set("contributors", rows)
		}
	}
	if brands := vals(m["brands"]); len(brands) > 0 {
		rows := [][]string{}
		for _, b := range brands {
			bm := asMap(b)
			if bm == nil {
				continue
			}
			rows = append(rows, []string{str(bm, "name"), str(bm, "productType")})
		}
		if len(rows) > 0 {
			set("brands", rows)
		}
	}
	if modelNames := listStrings(m["modelNames"]); len(modelNames) > 0 {
		set("model_names", modelNames)
	}
	if related := relatedRows(m); len(related) > 0 {
		set("related", related)
	}
	if fam == "articles" {
		if raw, ok := m["content"].(string); ok && strings.TrimSpace(raw) != "" {
			ctx["content_html"] = richHTML(raw)
		}
	}
	exclude := map[string]bool{
		"recordType": true, "licence": true, "dateModified": true, "displayTitle": true, "title": true,
		"id": true, "media": true, "associations": true, "dimensions": true, "storages": true,
		"collectionEvent": true, "collectionSite": true, "taxonomy": true, "authors": true,
		"contributors": true, "brands": true, "modelNames": true, "content": true, "contentSummary": true,
		"relatedItemIds": true, "relatedSpecimenIds": true, "relatedArticleIds": true, "relatedSpeciesIds": true,
		"parentArticleId": true, "childArticleIds": true, "parentItemId": true,
	}
	for _, k := range []string{"category", "discipline", "type", "registrationNumber", "objectName", "objectSummary", "physicalDescription", "inscription", "significance", "isdDescriptionOfContent", "acquisitionInformation", "acknowledgement", "museumLocation", "typeStatus", "identifiedBy", "dateIdentified", "qualifier", "qualifierRank", "numberOfSpecimens", "clutchSize", "sex", "stageOrAge", "scientificGroup", "animalType", "animalSubType", "maximumSize", "diet", "fastFact", "habitat", "distribution", "biology", "generalDescription", "briefId", "hazards", "endemicity", "commercial", "flightStart", "flightEnd", "yearWritten", "web", "modelScale", "shape", "collectionNames", "collectingAreas", "classifications", "keywords", "habitats", "dietCategories", "conservationStatuses", "whereToLook", "whenActive", "plants", "depths", "waterColumnLocations", "colours", "localities", "types"} {
		exclude[k] = true
	}
	if rows := fieldRows(fam, m, exclude, true); len(rows) > 0 {
		ctx["fields"] = rows
	}

	var bodyParts []string
	for _, k := range []string{"objectSummary", "physicalDescription", "inscription", "significance", "isdDescriptionOfContent", "significance", "acquisitionInformation", "acknowledgement", "habitat", "distribution", "biology", "generalDescription", "fastFact", "habitat", "contentSummary"} {
		if s := clean(m[k]); s != "" {
			bodyParts = append(bodyParts, s)
		}
	}
	if fam == "articles" {
		if s := stripTags(str(m, "content")); s != "" {
			bodyParts = append(bodyParts, s)
		}
	}
	if rows, ok := ctx["tax_ranks"].([][]string); ok {
		for _, row := range rows {
			bodyParts = append(bodyParts, row[0]+": "+row[1])
		}
	}
	for _, k := range []string{"assoc", "dims", "event", "site", "storages", "authors"} {
		if rows, ok := ctx[k].([][]string); ok {
			for _, row := range rows {
				bodyParts = append(bodyParts, strings.Join(row, " "))
			}
		}
	}
	if fields, ok := ctx["fields"].([][]string); ok {
		for _, row := range fields {
			bodyParts = append(bodyParts, row[0]+": "+row[1])
		}
	}
	body := truncRunes(strings.Join(bodyParts, " "), 12000)
	summary := ctx["summary"]
	if summary == nil {
		summary = ctx["general_description"]
	}
	if summary == nil {
		summary = ctx["content_summary"]
	}
	if summary == nil {
		summary = metaDescription(m, fam)
	}
	search := map[string]any{
		"id": rid, "family": fam, "url": "/" + rid, "title": title, "title_html": titleHTML,
		"meta": ctx["m"], "registration_number": clean(m["registrationNumber"]),
		"category": clean(m["category"]), "discipline": clean(m["discipline"]),
		"scientific_group": clean(m["scientificGroup"]), "collection_names": strings.Join(listStrings(m["collectionNames"]), "; "),
		"taxonomy": ctx["tax_name"], "keywords": strings.Join(listStrings(m["keywords"]), "; "),
		"summary": clean(summary), "body": body,
	}
	if mode == "agent" {
		ctx = compactAgentContext(ctx, fam)
	} else {
		ctx["facts"] = faithfulFacts(ctx, fam)
		if lic, ok := ctx["licence"].(map[string]any); ok {
			ctx["ln"], _ = lic["name"].(string)
			ctx["lu"], _ = lic["uri"].(string)
		}
		ctx["hln"] = ctx["ln"] != ""
		ctx["hlu"] = ctx["lu"] != ""
		ctx["mr"] = mediaRows(ctx["media"])
		delete(ctx, "media")
		ctx["hm"] = len(ctx["mr"].([]any)) > 0
		ctx["mc"] = len(ctx["mr"].([]any))
		if rel, ok := ctx["related"].([][]string); ok {
			ctx["hr"] = len(rel) > 0
		} else {
			ctx["hr"] = false
		}
		keep := map[string]bool{"f": true, "fl": true, "id": true, "num": true, "rid": true, "url": true, "t": true, "title_html": true, "m": true, "licence": true, "mod": true, "related": true, "mr": true, "hm": true, "mc": true, "hr": true, "ln": true, "lu": true, "hln": true, "hlu": true, "cat": true, "disc": true, "reg": true, "scientific_group": true, "animal_type": true, "animal_sub_type": true, "endemicity": true, "types": true, "year_written": true, "summary": true, "physical": true, "inscription": true, "significance": true, "isd_content": true, "general_description": true, "biology": true, "habitat": true, "distribution": true, "hazards": true, "fast_fact": true, "content_summary": true, "content_html": true, "facts": true}
		for k := range ctx {
			if !keep[k] {
				delete(ctx, k)
			}
		}
	}
	return ctx, search, nil
}

func compactAgentContext(c map[string]any, fam string) map[string]any {
	licName, licURI := "", ""
	if lic, ok := c["licence"].(map[string]any); ok {
		licName, _ = lic["name"].(string)
		licURI, _ = lic["uri"].(string)
	}
	out := map[string]any{
		"f": fam, "fl": c["fl"], "id": c["id"], "num": c["num"], "rid": c["rid"],
		"url": c["url"], "t": c["t"], "th": c["title_html"], "m": c["m"],
		"ln": licName, "lu": licURI, "mod": c["mod"], "bh": c["content_html"], "x": []any{}, "rel": []any{}, "media": []any{},
	}
	if bh, ok := c["content_html"]; !ok {
		out["bh"] = ""
	} else {
		out["bh"] = bh
	}
	lines := []string{}
	add := func(label string, v any) {
		if isEmpty(v) {
			return
		}
		switch val := v.(type) {
		case string:
			if strings.TrimSpace(val) != "" {
				lines = append(lines, label+": "+val)
			}
		case []string:
			if len(val) > 0 {
				lines = append(lines, label+": "+strings.Join(val, "; "))
			}
		case [][]string:
			for _, row := range val {
				cleanRow := []string{}
				for _, cell := range row {
					if cell != "" {
						cleanRow = append(cleanRow, cell)
					}
				}
				if len(cleanRow) > 0 {
					lines = append(lines, label+": "+strings.Join(cleanRow, " — "))
				}
			}
		}
	}
	for _, p := range [][2]string{
		{"cat", "Category"}, {"disc", "Discipline"}, {"type", "Record type"}, {"reg", "Registration number"},
		{"object_name", "Object name"}, {"scientific_group", "Scientific group"}, {"animal_type", "Animal type"},
		{"animal_sub_type", "Animal subtype"}, {"tax_name", "Scientific name"}, {"common_name", "Common name"},
		{"tax_author", "Author"}, {"type_status", "Type status"}, {"count", "Number of specimens"},
		{"sex", "Sex"}, {"stage", "Stage or age"}, {"identified_by", "Identified by"},
		{"date_identified", "Date identified"}, {"clutch", "Clutch size"}, {"maximum_size", "Maximum size"},
		{"diet", "Diet"}, {"habitat", "Habitat"}, {"distribution", "Distribution"}, {"biology", "Biology"},
		{"general_description", "General description"}, {"fast_fact", "Fast fact"}, {"endemicity", "Endemicity"},
		{"hazards", "Hazards"}, {"commercial", "Commercial"}, {"year_written", "Year written"},
		{"qualifier", "Qualifier"}, {"qualifier_rank", "Qualifier rank"}, {"brief_id", "Brief ID"},
		{"web", "Web"}, {"acq", "Acquisition"}, {"ack", "Acknowledgement"}, {"location", "Museum location"},
		{"shape", "Shape"}, {"model_scale", "Model scale"}, {"flight_start", "Flight start"}, {"flight_end", "Flight end"},
		{"content_summary", "Content summary"}, {"summary", "Summary"}, {"physical", "Physical description"},
		{"inscription", "Inscriptions"}, {"significance", "Significance"}, {"isd_content", "Description of content"},
		{"collections", "Collection"}, {"areas", "Collecting area"}, {"classifications", "Classifications"},
		{"keywords", "Keywords"}, {"habitats", "Habitats"}, {"diet_categories", "Diet categories"},
		{"conservation_statuses", "Conservation status"}, {"where_to_look", "Where to look"}, {"when_active", "When active"},
		{"plants", "Plants"}, {"depths", "Depths"}, {"water_column_locations", "Water column"},
		{"colours", "Colours"}, {"localities", "Localities"}, {"types", "Types"},
	} {
		add(p[1], c[p[0]])
	}
	for _, p := range [][2]string{
		{"assoc", "Association"}, {"dims", "Dimensions"}, {"storages", "Storage"}, {"event", "Collection event"},
		{"site", "Collection site"}, {"tax_ranks", "Taxonomy"}, {"authors", "Author"},
		{"contributors", "Contributor"}, {"brands", "Brand"}, {"fields", "Detail"},
	} {
		add(p[1], c[p[0]])
	}
	out["x"] = strings.Join(lines, "\n")
	media := []any{}
	if list, ok := c["media"].([]any); ok {
		for _, raw := range list {
			m := asMap(raw)
			if m == nil {
				continue
			}
			lic := asMap(m["licence"])
			parts := make([]string, 0, 6)
			for _, v := range []string{str(m, "type"), str(m, "id"), str(m, "caption"), str(m, "rights"), clean(lic["name"]), strings.Join(listStrings(m["creators"]), "; ")} {
				if v != "" {
					parts = append(parts, v)
				}
			}
			if w, h := int64Val(m["width"]), int64Val(m["height"]); w > 0 && h > 0 {
				parts = append(parts, fmt.Sprintf("%d×%d px", w, h))
			}
			media = append(media, []string{strings.Join(parts, " · "), str(m, "link")})
		}
	}
	out["media"] = media
	rel := []any{}
	if list, ok := c["related"].([][]string); ok {
		for _, row := range list {
			if len(row) >= 2 {
				rel = append(rel, []string{row[0], row[1]})
			}
		}
	}
	out["rel"] = rel
	out["hm"] = len(media) > 0
	out["mc"] = len(media)
	out["hr"] = len(rel) > 0
	out["hb"] = out["bh"] != ""
	out["hln"] = licName != ""
	out["hlu"] = licURI != ""
	out["ht"] = out["t"] != ""
	return out
}

func faithfulFacts(ctx map[string]any, fam string) string {
	order := []string{"cat", "disc", "type", "scientific_group", "reg", "object_name", "tax_name", "common_name", "tax_author", "count", "sex", "stage", "type_status", "identified_by", "date_identified", "qualifier", "qualifier_rank", "collections", "areas", "classifications", "keywords", "habitats", "diet", "diet_categories", "maximum_size", "depths", "water_column_locations", "colours", "conservation_statuses", "commercial", "year_written", "types", "localities", "acq", "ack", "location", "assoc", "dims", "storages", "event", "site", "tax_ranks", "authors", "contributors", "brands", "fields"}
	seen := map[string]bool{}
	skip := map[string]bool{"f": true, "fl": true, "id": true, "num": true, "rid": true, "url": true, "t": true, "title_html": true, "m": true, "licence": true, "mod": true, "media": true, "related": true, "sections": true, "summary": true, "physical": true, "inscription": true, "significance": true, "isd_content": true, "general_description": true, "biology": true, "habitat": true, "distribution": true, "hazards": true, "fast_fact": true, "content_summary": true, "content_html": true}
	lines := []string{}
	appendKey := func(k string) {
		if seen[k] || skip[k] {
			return
		}
		seen[k] = true
		v, ok := ctx[k]
		if !ok || isEmpty(v) {
			return
		}
		if k == "fields" {
			if rows, ok := v.([][]string); ok {
				for _, row := range rows {
					if len(row) >= 2 && row[1] != "" {
						lines = append(lines, row[0]+": "+row[1])
					}
				}
			}
			return
		}
		switch val := v.(type) {
		case string:
			if strings.TrimSpace(val) != "" {
				lines = append(lines, humanLabel(k)+": "+val)
			}
		case []string:
			if len(val) > 0 {
				lines = append(lines, humanLabel(k)+": "+strings.Join(val, "; "))
			}
		case [][]string:
			for _, row := range val {
				parts := make([]string, 0, len(row))
				for _, cell := range row {
					if cell != "" {
						parts = append(parts, cell)
					}
				}
				if len(parts) > 0 {
					lines = append(lines, humanLabel(k)+": "+strings.Join(parts, " — "))
				}
			}
		}
	}
	for _, k := range order {
		appendKey(k)
	}
	extras := make([]string, 0)
	for k := range ctx {
		if !seen[k] {
			extras = append(extras, k)
		}
	}
	sort.Strings(extras)
	for _, k := range extras {
		appendKey(k)
	}
	return strings.Join(lines, "\n")
}

func encodeJSON(v any) []byte {
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(v)
	return bytes.TrimSuffix(b.Bytes(), []byte("\n"))
}

func writeJSON(path string, v any) error {
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		return err
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, encodeJSON(v), 0644); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}

type pageTask struct {
	seq  int
	fam  string
	path string
}

type pageResult struct {
	seq      int
	fam      string
	tracked  []byte
	routes   []byte
	search   []byte
	records  int
	ctxBytes int64
	err      error
}

func processPage(t pageTask, rawRoot, root, mode string, limit int) pageResult {
	res := pageResult{seq: t.seq, fam: t.fam}
	f, err := os.Open(t.path)
	if err != nil {
		res.err = err
		return res
	}
	defer f.Close()
	gz, err := gzip.NewReader(f)
	if err != nil {
		res.err = err
		return res
	}
	defer gz.Close()
	data, err := io.ReadAll(gz)
	if err != nil {
		res.err = err
		return res
	}
	var list []map[string]any
	if err := json.Unmarshal(data, &list); err != nil {
		var anys []any
		if err2 := json.Unmarshal(data, &anys); err2 != nil {
			res.err = err
			return res
		}
		for _, x := range anys {
			if m := asMap(x); m != nil {
				list = append(list, m)
			}
		}
	}
	var tb, rb, sb bytes.Buffer
	for i, m := range list {
		if limit > 0 && i >= limit {
			break
		}
		ctx, srch, err := buildRecord(m, t.fam, mode)
		if err != nil {
			continue
		}
		rid := ctx["id"].(string)
		ctxPath := filepath.Join(root, "generated", "data", "routes", rid+".json")
		b := encodeJSON(ctx)
		if err := os.WriteFile(ctxPath, b, 0644); err != nil {
			res.err = err
			return res
		}
		res.ctxBytes += int64(len(b))
		tb.Write(encodeJSON(map[string]any{"name": rid, "title": "", "template": familyTemplate[t.fam]}))
		tb.WriteByte('\n')
		rb.Write(encodeJSON(map[string]any{"id": rid, "url": "/" + rid, "family": t.fam, "title": ctx["t"]}))
		rb.WriteByte('\n')
		sb.Write(encodeJSON(srch))
		sb.WriteByte('\n')
		res.records++
	}
	res.tracked = tb.Bytes()
	res.routes = rb.Bytes()
	res.search = sb.Bytes()
	return res
}

func rawPages(rawRoot string) ([]pageTask, error) {
	tasks := []pageTask{}
	seq := 0
	for _, fam := range families {
		files, err := filepath.Glob(filepath.Join(rawRoot, fam, "page-*.json.gz"))
		if err != nil {
			return nil, err
		}
		sort.Strings(files)
		if len(files) == 0 {
			return nil, fmt.Errorf("no raw pages for %s under %s", fam, rawRoot)
		}
		for _, p := range files {
			tasks = append(tasks, pageTask{seq: seq, fam: fam, path: p})
			seq++
		}
	}
	return tasks, nil
}

func countValidPages(rawRoot string) (map[string]int, map[string]int, error) {
	pages := map[string]int{}
	records := map[string]int{}
	for _, fam := range families {
		files, _ := filepath.Glob(filepath.Join(rawRoot, fam, "page-*.json.gz"))
		pages[fam] = len(files)
		for _, p := range files {
			f, err := os.Open(p)
			if err != nil {
				continue
			}
			gz, err := gzip.NewReader(f)
			if err != nil {
				f.Close()
				continue
			}
			var list []any
			dec := json.NewDecoder(gz)
			if err := dec.Decode(&list); err == nil {
				records[fam] += len(list)
			}
			gz.Close()
			f.Close()
		}
	}
	return pages, records, nil
}

type PrepMeta struct {
	Mode         string         `json:"mode"`
	Generated    string         `json:"generated_at"`
	Routes       int            `json:"routes"`
	Records      int            `json:"records"`
	Families     map[string]int `json:"families"`
	Pages        map[string]int `json:"pages"`
	Workers      int            `json:"workers"`
	Seconds      float64        `json:"seconds"`
	ContextBytes int64          `json:"context_bytes"`
	SearchBytes  int64          `json:"search_bytes"`
}

func basePages(meta PrepMeta, root string) ([]map[string]any, error) {
	counts := []map[string]any{}
	for _, fam := range families {
		counts = append(counts, map[string]any{"key": fam, "label": familyLabels[fam], "count": meta.Families[fam], "url": "/search?family=" + fam})
	}
	total := meta.Records
	mkctx := func(name, title string, extra map[string]any) map[string]any {
		ctx := map[string]any{
			"f": "pages", "id": name, "rid": name, "url": "/" + name, "t": title, "title_html": html.EscapeString(title),
			"m":       "Museums Victoria Collections migration experiment: " + title,
			"licence": map[string]any{"name": "See record-level rights", "short": "Mixed", "uri": ""},
			"mod":     meta.Generated, "media": []any{}, "counts": counts, "total": total,
			"mode": meta.Mode, "generated": meta.Generated,
		}
		for k, v := range extra {
			ctx[k] = v
		}
		return ctx
	}
	pages := []struct {
		name, title, tpl, url string
		ctx                   map[string]any
	}{
		{"index", "Museums Victoria Collections — experimental migration", "templates/index.html", "/", mkctx("index", "Museums Victoria Collections — experimental migration", nil)},
		{"search", "Search the collections — Museums Victoria Collections", "templates/search.html", "/search", mkctx("search", "Search the collections", nil)},
		{"about", "About this migration — Museums Victoria Collections", "templates/about.html", "/about", mkctx("about", "About this migration", nil)},
		{"licences", "Data, rights and attribution — Museums Victoria Collections", "templates/licences.html", "/licences", mkctx("licences", "Data, rights and attribution", nil)},
		{"collections", "Collections — Museums Victoria Collections", "templates/collections.html", "/collections", mkctx("collections", "Collections", nil)},
		{"developers", "Developers and API data — Museums Victoria Collections", "templates/developers.html", "/developers", mkctx("developers", "Developers and API data", nil)},
		{"aquarium", "Aquarium — Museums Victoria Collections", "templates/aquarium.html", "/aquarium", mkctx("aquarium", "Aquarium", nil)},
		{"closewindow", "Close window — Museums Victoria Collections", "templates/closewindow.html", "/closewindow", mkctx("closewindow", "Close window", nil)},
	}
	out := []map[string]any{}
	for _, p := range pages {
		if err := writeJSON(filepath.Join(root, "generated", "data", "routes", p.name+".json"), p.ctx); err != nil {
			return nil, err
		}
		out = append(out, map[string]any{"name": p.name, "title": p.title, "template": p.tpl, "url": p.url})
	}
	return out, nil
}

func runFull(opt Options, meta PrepMeta, t0 time.Time) error {
	rawRoot := opt.raw
	if rawRoot == "" {
		rawRoot = filepath.Join(opt.root, "..", "data", "mv", "raw")
	}
	if len(opt.changed) > 0 {
		return runIncremental(opt, meta)
	}
	tasks, err := rawPages(rawRoot)
	if err != nil {
		return err
	}
	gen := filepath.Join(opt.root, "generated")
	for _, d := range []string{filepath.Join(gen, "data", "routes"), filepath.Join(gen, "search"), filepath.Join(opt.root, ".nift")} {
		if err := os.MkdirAll(d, 0755); err != nil {
			return err
		}
	}
	for _, fam := range families {
		if err := os.MkdirAll(filepath.Join(gen, "data", "routes", fam), 0755); err != nil {
			return err
		}
	}
	workers := opt.workers
	if workers <= 0 {
		workers = runtime.NumCPU()
	}
	if workers > 32 {
		workers = 32
	}
	if workers < 1 {
		workers = 1
	}
	trackedPath := filepath.Join(opt.root, ".nift", "tracked.json")
	trackedTmp := trackedPath + ".tmp"
	tf, err := os.Create(trackedTmp)
	if err != nil {
		return err
	}
	tw := bufio.NewWriterSize(tf, 1<<20)
	tw.WriteString("{\"tracked\":[\n")
	routesPath := filepath.Join(gen, "routes.jsonl")
	rf, err := os.Create(routesPath)
	if err != nil {
		return err
	}
	rw := bufio.NewWriterSize(rf, 1<<20)
	searchFiles := map[string]*bufio.Writer{}
	searchHandles := map[string]*os.File{}
	for _, fam := range families {
		f, err := os.Create(filepath.Join(gen, "search", fam+".jsonl"))
		if err != nil {
			return err
		}
		searchHandles[fam] = f
		searchFiles[fam] = bufio.NewWriterSize(f, 1<<20)
	}
	jobs := make(chan pageTask, workers*2)
	results := make(chan pageResult, workers*2)
	var wg sync.WaitGroup
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for task := range jobs {
				results <- processPage(task, rawRoot, opt.root, opt.mode, 0)
			}
		}()
	}
	go func() {
		for _, t := range tasks {
			jobs <- t
		}
		close(jobs)
		wg.Wait()
		close(results)
	}()
	pending := map[int]pageResult{}
	nextSeq := 0
	knownSeq := map[int]bool{}
	for _, t := range tasks {
		knownSeq[t.seq] = true
	}
	first := true
	trackedCount := 0
	for r := range results {
		if r.err != nil {
			return fmt.Errorf("prepare %s: %w", r.fam, r.err)
		}
		pending[r.seq] = r
		for {
			cur, ok := pending[nextSeq]
			if !ok {
				break
			}
			delete(pending, nextSeq)
			if cur.tracked != nil {
				for _, line := range bytes.Split(bytes.TrimSpace(cur.tracked), []byte("\n")) {
					if len(line) == 0 {
						continue
					}
					if !first {
						tw.WriteString(",\n")
					}
					first = false
					tw.Write(line)
					trackedCount++
				}
			}
			if cur.routes != nil {
				rw.Write(cur.routes)
			}
			if cur.search != nil {
				if w := searchFiles[cur.fam]; w != nil {
					w.Write(cur.search)
				}
			}
			meta.Records += cur.records
			meta.Families[cur.fam] += cur.records
			meta.ContextBytes += cur.ctxBytes
			meta.SearchBytes += int64(len(cur.search))
			nextSeq++
			// report progress periodically
			if trackedCount > 0 && trackedCount%100000 < 1000 {
				fmt.Fprintf(os.Stderr, "prepared %d records...\n", trackedCount)
			}
		}
	}
	if nextSeq != len(tasks) {
		return fmt.Errorf("internal sequencing error: got %d of %d pages", nextSeq, len(tasks))
	}
	meta.Routes = trackedCount
	base, err := basePages(meta, opt.root)
	if err != nil {
		return err
	}
	for _, p := range base {
		if !first {
			tw.WriteString(",\n")
		}
		first = false
		tw.Write(encodeJSON(map[string]any{"name": p["name"], "title": p["title"], "template": p["template"]}))
		trackedCount++
		rw.Write(encodeJSON(map[string]any{"id": p["name"], "url": p["url"], "family": "pages", "title": p["title"]}))
		rw.WriteByte('\n')
	}
	meta.Routes = trackedCount
	tw.WriteString("\n]}\n")
	if err := tw.Flush(); err != nil {
		return err
	}
	if err := tf.Close(); err != nil {
		return err
	}
	if err := os.Rename(trackedTmp, trackedPath); err != nil {
		return err
	}
	if err := rw.Flush(); err != nil {
		return err
	}
	if err := rf.Close(); err != nil {
		return err
	}
	for fam, w := range searchFiles {
		if err := w.Flush(); err != nil {
			return err
		}
		if err := searchHandles[fam].Close(); err != nil {
			return err
		}
	}
	meta.Workers = workers
	meta.Generated = time.Now().UTC().Format(time.RFC3339)
	meta.Seconds = time.Since(t0).Seconds()
	if err := writeJSON(filepath.Join(gen, "prepare-meta.json"), meta); err != nil {
		return err
	}
	report := map[string]any{"engine": "go", "mode": opt.mode, "seconds": meta.Seconds, "routes": meta.Routes, "families": meta.Families, "workers": workers, "context_bytes": meta.ContextBytes, "search_bytes": meta.SearchBytes, "raw": rawRoot}
	_ = writeJSON(filepath.Join(gen, "prepare-report.json"), report)
	fmt.Println(string(encodeJSON(report)))
	return nil
}

func trackedContains(path, rid string) (bool, error) {
	f, err := os.Open(path)
	if err != nil {
		return false, err
	}
	defer f.Close()
	prefix := []byte(`{"name":"` + rid + `"`)
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 64*1024), 1<<20)
	for sc.Scan() {
		line := bytes.TrimSpace(sc.Bytes())
		if bytes.HasPrefix(line, prefix) {
			return true, nil
		}
	}
	return false, sc.Err()
}

func rewriteTracked(path string, addLine []byte, deleteRID string) error {
	in, err := os.Open(path)
	if err != nil {
		return err
	}
	tmp := path + ".tmp"
	out, err := os.Create(tmp)
	if err != nil {
		in.Close()
		return err
	}
	w := bufio.NewWriterSize(out, 1<<20)
	w.WriteString("{\"tracked\":[\n")
	first := true
	prefix := []byte(`{"name":"` + deleteRID + `"`)
	sc := bufio.NewScanner(in)
	sc.Buffer(make([]byte, 64*1024), 1<<20)
	for sc.Scan() {
		line := bytes.TrimSpace(sc.Bytes())
		if len(line) < 10 || !bytes.HasPrefix(line, []byte(`{"name":"`)) {
			continue
		}
		if deleteRID != "" && bytes.HasPrefix(line, prefix) {
			continue
		}
		line = bytes.TrimSuffix(line, []byte(","))
		if !first {
			w.WriteString(",\n")
		}
		first = false
		w.Write(line)
	}
	if err := sc.Err(); err != nil {
		in.Close()
		out.Close()
		os.Remove(tmp)
		return err
	}
	in.Close()
	if len(addLine) > 0 {
		if !first {
			w.WriteString(",\n")
		}
		w.Write(addLine)
	}
	w.WriteString("\n]}\n")
	if err := w.Flush(); err != nil {
		out.Close()
		os.Remove(tmp)
		return err
	}
	if err := out.Close(); err != nil {
		os.Remove(tmp)
		return err
	}
	return os.Rename(tmp, path)
}

type trackEntry struct {
	Name     string `json:"name"`
	Title    any    `json:"title,omitempty"`
	Template string `json:"template,omitempty"`
}

func runIncremental(opt Options, meta PrepMeta) error {
	gen := filepath.Join(opt.root, "generated")
	metaPath := filepath.Join(gen, "prepare-meta.json")
	if b, err := os.ReadFile(metaPath); err == nil {
		_ = json.Unmarshal(b, &meta)
	}
	if meta.Families == nil {
		meta.Families = map[string]int{}
	}
	if meta.Mode == "" {
		meta.Mode = opt.mode
	}
	meta.Mode = opt.mode
	// Tracked registry is line-oriented in this implementation:
	// {"tracked":[\n<entry>,\n<entry>\n]}\n
	trackedPath := filepath.Join(opt.root, ".nift", "tracked.json")
	lineMode := false
	if f, err := os.Open(trackedPath); err == nil {
		br := bufio.NewReader(f)
		line, _ := br.ReadString('\n')
		f.Close()
		lineMode = line == "{\"tracked\":[\n"
	}
	if !lineMode {
		return fmt.Errorf("tracked registry is not in the optimized line format; run a full preparation once")
	}
	countsChanged := false
	// read events
	type event struct {
		Op     string         `json:"op"`
		Record map[string]any `json:"record"`
		Family string         `json:"family"`
		ID     string         `json:"id"`
	}
	changesPath := filepath.Join(gen, "changes.jsonl")
	changesFile, err := os.Create(changesPath)
	if err != nil {
		return err
	}
	changesWriter := bufio.NewWriterSize(changesFile, 1<<20)
	changedCount := 0
	for _, eventPath := range opt.changed {
		eb, err := os.ReadFile(eventPath)
		if err != nil {
			return err
		}
		var events []event
		if err := json.Unmarshal(eb, &events); err != nil {
			var one event
			if err2 := json.Unmarshal(eb, &one); err2 != nil {
				return fmt.Errorf("event %s: %w", eventPath, err)
			}
			events = []event{one}
		}
		for _, ev := range events {
			op := strings.ToLower(strings.TrimSpace(ev.Op))
			if op == "" {
				op = "update"
			}
			var rid, fam string
			if ev.Record != nil {
				fam = clean(ev.Record["recordType"])
				if fam == "item" {
					fam = "items"
				}
				if fam == "specimen" {
					fam = "specimens"
				}
				if fam == "article" {
					fam = "articles"
				}
				if fam == "" {
					if id := clean(ev.Record["id"]); strings.Contains(id, "/") {
						fam = strings.SplitN(id, "/", 2)[0]
					}
				}
				var ok bool
				rid, _, ok = recordID(ev.Record, fam)
				if !ok {
					return fmt.Errorf("event record missing id")
				}
				if _, exists := familyTemplate[fam]; !exists {
					return fmt.Errorf("unsupported family %q", fam)
				}
			} else {
				rid = ev.ID
				fam = ev.Family
				if rid == "" || fam == "" {
					return fmt.Errorf("event %s missing record or id/family", eventPath)
				}
			}
			found, err := trackedContains(trackedPath, rid)
			if err != nil {
				return err
			}
			if op == "update" && !found {
				return fmt.Errorf("update target %s not found", rid)
			}
			if op == "delete" && !found {
				return fmt.Errorf("delete target %s not found", rid)
			}
			if op == "add" && found {
				return fmt.Errorf("add target %s already exists", rid)
			}
			// update search JSONL
			searchPath := filepath.Join(gen, "search", fam+".jsonl")
			searchLine := []byte(nil)
			if op != "delete" {
				if ev.Record == nil {
					return fmt.Errorf("op %s requires record", op)
				}
				ctx, srch, err := buildRecord(ev.Record, fam, opt.mode)
				if err != nil {
					return err
				}
				ctxPath := filepath.Join(gen, "data", "routes", rid+".json")
				if err := os.MkdirAll(filepath.Dir(ctxPath), 0755); err != nil {
					return err
				}
				if err := os.WriteFile(ctxPath, encodeJSON(ctx), 0644); err != nil {
					return err
				}
				searchLine = encodeJSON(srch)
				if op == "add" {
					entry := encodeJSON(map[string]any{"name": rid, "title": "", "template": familyTemplate[fam]})
					if err := rewriteTracked(trackedPath, entry, ""); err != nil {
						return err
					}
					countsChanged = true
					meta.Records++
					meta.Routes++
					meta.Families[fam]++
					// route line append
					rf, err := os.OpenFile(filepath.Join(gen, "routes.jsonl"), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0644)
					if err != nil {
						return err
					}
					rf.Write(encodeJSON(map[string]any{"id": rid, "url": "/" + rid, "family": fam, "title": ctx["t"]}))
					rf.Write([]byte("\n"))
					rf.Close()
				}
			} else {
				if err := rewriteTracked(trackedPath, nil, rid); err != nil {
					return err
				}
				countsChanged = true
				meta.Records--
				meta.Routes--
				meta.Families[fam]--
				ctxPath := filepath.Join(gen, "data", "routes", rid+".json")
				_ = os.Remove(ctxPath)
				outPath := filepath.Join(opt.root, "public", rid+".html")
				_ = os.Remove(outPath)
				// rewrite routes without rid
				rewriteRoutes(filepath.Join(gen, "routes.jsonl"), rid, nil)
			}
			oldLine, err := rewriteSearchFile(searchPath, rid, searchLine)
			if err != nil {
				return err
			}
			change := map[string]any{"op": op, "id": rid, "family": fam}
			if len(oldLine) > 0 {
				change["old"] = json.RawMessage(oldLine)
			}
			if len(searchLine) > 0 {
				change["new"] = json.RawMessage(searchLine)
			}
			changesWriter.Write(encodeJSON(change))
			changesWriter.WriteByte('\n')
			changedCount++
			fmt.Fprintf(os.Stderr, "incremental %s %s\n", op, rid)
		}
	}
	if err := changesWriter.Flush(); err != nil {
		return err
	}
	if err := changesFile.Close(); err != nil {
		return err
	}
	meta.Workers = opt.workers
	meta.Generated = time.Now().UTC().Format(time.RFC3339)
	meta.Seconds = 0
	if err := writeJSON(metaPath, meta); err != nil {
		return err
	}
	if countsChanged {
		if _, err := basePages(meta, opt.root); err != nil {
			return err
		}
	}
	report := map[string]any{"engine": "go", "mode": "incremental", "events": changedCount, "routes": meta.Routes, "families": meta.Families}
	_ = writeJSON(filepath.Join(gen, "prepare-report.json"), report)
	fmt.Println(string(encodeJSON(report)))
	return nil
}

func rewriteSearchFile(path, rid string, newLine []byte) ([]byte, error) {
	var oldLine []byte
	in, err := os.Open(path)
	if err != nil {
		if os.IsNotExist(err) {
			if newLine == nil {
				return nil, nil
			}
			in = nil
		} else {
			return nil, err
		}
	}
	tmp := path + ".tmp"
	out, err := os.Create(tmp)
	if err != nil {
		if in != nil {
			in.Close()
		}
		return nil, err
	}
	w := bufio.NewWriterSize(out, 1<<20)
	if in != nil {
		sc := bufio.NewScanner(in)
		sc.Buffer(make([]byte, 1<<20), 1<<26)
		needle := []byte(`"id":"` + rid + `"`)
		for sc.Scan() {
			line := sc.Bytes()
			if bytes.Contains(line, needle) {
				oldLine = append(oldLine[:0], line...)
				continue
			}
			w.Write(line)
			w.WriteByte('\n')
		}
		in.Close()
		if err := sc.Err(); err != nil {
			out.Close()
			return nil, err
		}
	}
	if newLine != nil {
		w.Write(newLine)
		w.WriteByte('\n')
	}
	if err := w.Flush(); err != nil {
		out.Close()
		return nil, err
	}
	if err := out.Close(); err != nil {
		return nil, err
	}
	return oldLine, os.Rename(tmp, path)
}

func rewriteRoutes(path, rid string, newLine []byte) error {
	in, err := os.Open(path)
	if err != nil {
		if os.IsNotExist(err) {
			return nil
		}
		return err
	}
	defer in.Close()
	tmp := path + ".tmp"
	out, err := os.Create(tmp)
	if err != nil {
		return err
	}
	w := bufio.NewWriterSize(out, 1<<20)
	sc := bufio.NewScanner(in)
	sc.Buffer(make([]byte, 1<<20), 1<<26)
	needle := []byte(`"id":"` + rid + `"`)
	for sc.Scan() {
		line := sc.Bytes()
		if bytes.Contains(line, needle) {
			continue
		}
		w.Write(line)
		w.WriteByte('\n')
	}
	if err := sc.Err(); err != nil {
		out.Close()
		return err
	}
	if newLine != nil {
		w.Write(newLine)
		w.WriteByte('\n')
	}
	if err := w.Flush(); err != nil {
		out.Close()
		return err
	}
	if err := out.Close(); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}

func main() {
	opt := Options{}
	flag.StringVar(&opt.root, "root", ".", "project root")
	flag.StringVar(&opt.raw, "raw", "", "raw API page directory")
	flag.StringVar(&opt.mode, "mode", "faithful", "repository mode: faithful or agent")
	flag.IntVar(&opt.workers, "workers", 0, "worker count")
	flag.Var(&opt.changed, "changed", "change-event JSON file (repeatable)")
	validate := flag.Bool("validate-only", false, "only validate raw pages and counts")
	cpuprofile := flag.String("cpuprofile", "", "write CPU profile to file")
	memprofile := flag.String("memprofile", "", "write heap profile to file")
	previewEvent := flag.String("preview-event", "", "build one normalized context from a change-event JSON without mutating the project")
	previewOut := flag.String("preview-out", "", "output path for --preview-event context JSON")
	logo := flag.String("preview-template", "", "template path for the preview tracked entry")
	flag.Parse()
	if *previewEvent != "" {
		raw, err := os.ReadFile(*previewEvent)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		var ev struct {
			Op     string         `json:"op"`
			Record map[string]any `json:"record"`
		}
		if err := json.Unmarshal(bytes.TrimSpace(raw), &ev); err != nil {
			var list []struct {
				Op     string         `json:"op"`
				Record map[string]any `json:"record"`
			}
			if err2 := json.Unmarshal(raw, &list); err2 != nil || len(list) == 0 {
				fmt.Fprintln(os.Stderr, "invalid preview event")
				os.Exit(1)
			}
			ev.Op, ev.Record = list[0].Op, list[0].Record
		}
		if ev.Record == nil {
			fmt.Fprintln(os.Stderr, "preview event needs record")
			os.Exit(1)
		}
		fam := clean(ev.Record["recordType"])
		if fam == "item" {
			fam = "items"
		}
		if fam == "specimen" {
			fam = "specimens"
		}
		if fam == "article" {
			fam = "articles"
		}
		if fam == "" {
			if id := clean(ev.Record["id"]); strings.Contains(id, "/") {
				fam = strings.SplitN(id, "/", 2)[0]
			}
		}
		if _, ok := familyTemplate[fam]; !ok {
			fmt.Fprintln(os.Stderr, "unsupported preview family", fam)
			os.Exit(1)
		}
		ctx, _, err := buildRecord(ev.Record, fam, opt.mode)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		out := *previewOut
		if out == "" {
			fmt.Fprintln(os.Stderr, "--preview-out required")
			os.Exit(1)
		}
		if err := writeJSON(out, ctx); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		tpl := *logo
		if tpl == "" {
			tpl = familyTemplate[fam]
		}
		fmt.Println(string(encodeJSON(map[string]any{"context": out, "id": ctx["id"], "title": ctx["t"], "template": tpl})))
		return
	}
	t0 := time.Now()
	if *cpuprofile != "" {
		if f, err := os.Create(*cpuprofile); err == nil {
			pprof.StartCPUProfile(f)
			defer pprof.StopCPUProfile()
		}
	}
	if *memprofile != "" {
		defer func() {
			if f, err := os.Create(*memprofile); err == nil {
				pprof.WriteHeapProfile(f)
				f.Close()
			}
		}()
	}
	rawRoot := opt.raw
	if rawRoot == "" {
		if env := os.Getenv("MV_RAW"); env != "" {
			rawRoot = env
		} else {
			rawRoot = "/root/data/mv/raw"
		}
	}
	opt.raw = rawRoot
	meta := PrepMeta{Mode: opt.mode, Families: map[string]int{}, Pages: map[string]int{}}
	if *validate {
		pages, records, err := countValidPages(rawRoot)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		meta.Pages = pages
		meta.Families = records
		fmt.Println(string(encodeJSON(map[string]any{"valid": true, "pages": pages, "families": records, "total": meta.Records})))
		return
	}
	for _, fam := range families {
		files, _ := filepath.Glob(filepath.Join(rawRoot, fam, "page-*.json.gz"))
		meta.Pages[fam] = len(files)
	}
	if err := runFull(opt, meta, t0); err != nil {
		fmt.Fprintln(os.Stderr, "prepare failed:", err)
		os.Exit(1)
	}
}
