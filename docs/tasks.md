# DOCX Benchmark Task Taxonomy

A comprehensive framework for evaluating LLM agents on DOCX document processing tasks.

## Overview

This benchmark focuses on **DOCX-native capabilities** that differentiate real document processing from generic text QA. The taxonomy targets features specific to the Office Open XML format that enterprises, legal firms, and government organizations rely on daily.

---

## Category 1: Multimodal Elements

What makes DOCX more than plain text—visual and graphical content embedded in documents.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **Images** | Inline images, floating images, image anchoring | Extract all images with captions; Identify image positions relative to text |
| **Shapes** | Rectangles, arrows, callouts, flowchart shapes | Parse org chart structure; Extract text from shapes |
| **SmartArt** | Diagrams, hierarchies, process flows | Convert SmartArt to structured data; Identify diagram type |
| **Charts** | Embedded Excel charts, native charts | Extract chart data; Identify chart type and axes |
| **Drawings** | Canvas drawings, grouped objects | Identify drawing boundaries; Extract layered elements |
| **WordArt** | Stylized text objects | Extract WordArt text content |
| **Equations** | Math equations (OMML) | Parse LaTeX equivalent; Identify equation variables |

### Task Examples

1. **Image Extraction with Context** - Extract all images and their surrounding paragraph context
2. **Chart Data Recovery** - Convert an embedded chart back to tabular data
3. **Diagram Parsing** - Convert a SmartArt org chart to a hierarchical JSON structure
4. **Shape Text Extraction** - Extract all text from a flowchart's shapes in logical order

---

## Category 2: Formatting & Styles

The semantic layer of DOCX—how content is visually and structurally organized.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **Character Styles** | Bold, italic, underline, strikethrough, fonts, colors, highlighting | Identify emphasized terms; Extract highlighted text |
| **Paragraph Styles** | Headings (H1-H9), Normal, Quote, List styles | Reconstruct document hierarchy; Identify style inconsistencies |
| **Theme & Branding** | Colors, fonts, effects | Extract brand colors; Identify theme name |
| **Lists** | Bulleted, numbered, multi-level, custom bullets | Parse nested list structure; Convert to markdown |
| **Columns** | Multi-column layouts | Identify column boundaries; Extract per-column content |
| **Text Effects** | Shadow, reflection, glow, 3D | Identify decorative vs content text |
| **Typography** | Drop caps, line numbers, RTL/LTR, vertical text, non-breaking spaces | Create drop cap; Add line numbers; Handle mixed text directions |

### Task Examples

1. **Heading Hierarchy Extraction** - Build document outline from heading styles
2. **Style Consistency Check** - Identify paragraphs that deviate from expected styles
3. **Highlighted Text Extraction** - Extract all yellow-highlighted text (common for review)
4. **List Flattening** - Convert nested multi-level lists to flat numbered lists

---

## Category 3: Smart Fields & References

Dynamic and computed content that updates automatically.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **Table of Contents** | Auto-generated TOC, custom TOC | Verify TOC accuracy; Extract TOC structure |
| **Page Numbers** | Header/footer page numbers, "Page X of Y" | Identify pagination scheme |
| **Cross-References** | Figure refs, table refs, heading refs, bookmarks | Validate all cross-refs resolve; Find broken references |
| **Citations & Bibliography** | Zotero, Mendeley, native citations | Extract citation list; Identify citation style |
| **Hyperlinks** | Internal links, external URLs, mailto | Extract all links; Validate link targets |
| **Fields** | DATE, AUTHOR, FILENAME, custom fields | Extract all field values; Identify field types |
| **Footnotes & Endnotes** | Numbered notes, custom marks | Extract note content; Link notes to references |

### Task Examples

1. **TOC Validation** - Check if TOC entries match actual heading locations
2. **Broken Reference Detection** - Find all cross-references that don't resolve
3. **Citation Extraction** - Extract all citations in a consistent format
4. **Footnote Mapping** - Create a map of footnote markers to their content

---

## Category 4: Document Structure

Layout, organization, and page-level settings.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **Sections** | Section breaks, different headers per section | Identify section boundaries; Extract section-specific settings |
| **Headers & Footers** | First page different, odd/even, section-specific | Extract all header variants |
| **Page Layout** | Margins, orientation, paper size | Identify landscape pages; Extract margin values |
| **Breaks** | Page breaks, column breaks, line breaks | Identify intentional vs automatic breaks |
| **Text Boxes** | Positioned text containers | Extract text box content with position |
| **Watermarks & Backgrounds** | Text watermarks, image watermarks, page backgrounds, borders | Add DRAFT watermark; Extract watermark text; Add page borders |

### Task Examples

1. **Section Mapping** - Identify all sections and their unique properties
2. **Header Extraction** - Extract all header variations across sections
3. **Layout Analysis** - Identify pages with different orientations
4. **Text Box Ordering** - Extract text boxes in reading order

---

## Category 5: Tables & Data

Structured tabular content within documents.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **Simple Tables** | Basic grid tables | Convert to CSV/JSON |
| **Complex Tables** | Merged cells, nested tables, split cells | Parse merged cell spans; Handle nested structures |
| **Table Styles** | Banded rows, header rows, total rows | Identify semantic table regions |
| **Table Positioning** | Inline vs floating tables | Extract table context |

### Task Examples

1. **Table to JSON** - Convert a simple table to structured JSON
2. **Merged Cell Handling** - Parse a table with complex merged cells
3. **Nested Table Extraction** - Extract data from tables within tables
4. **Table Header Detection** - Identify which rows are headers vs data

---

## Category 6: Forms & Templates

Interactive, fillable, and template-based documents.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **Content Controls** | Rich text, plain text, dropdowns, checkboxes, date pickers | Extract form schema; Identify required fields |
| **Legacy Form Fields** | Text fields, checkboxes, dropdowns | Parse form structure |
| **Template Placeholders** | «FIELD» style placeholders | Identify all placeholders; Fill template with data |
| **Repeating Sections** | Repeating content controls | Identify repeating patterns |

### Task Examples

1. **Form Schema Extraction** - Extract all form fields with their types and constraints
2. **Template Population** - Fill a template with provided structured data
3. **Checkbox State Extraction** - Extract the state of all checkboxes in a form
4. **Dropdown Options Extraction** - List all dropdown fields with their options

---

## Category 7: Collaboration & Metadata

Document history, comments, and revision tracking.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **Comments** | Threaded comments, replies, resolved comments | Extract all comments with context; Identify comment threads |
| **Track Changes** | Insertions, deletions, formatting changes, moves | Reconstruct original/final versions; Summarize changes |
| **Document Properties** | Title, author, keywords, custom properties | Extract all metadata |
| **Revision History** | Version info, last modified by | Identify contributors |
| **Security & Protection** | Passwords, restrict editing, digital signatures, hidden text | Protect document; Detect protection status; Mark as final |
| **Document Comparison** | Compare versions, merge documents, split documents | Compare two DOCX files; Merge documents; Split by sections |

### Task Examples

1. **Comment Extraction** - Extract all comments with their anchored text
2. **Change Summary** - Summarize all tracked changes in a document
3. **Version Reconstruction** - Reconstruct the document before changes were made
4. **Metadata Extraction** - Extract all document properties including custom fields

---

## Category 8: Embedded & Linked Content

External files and objects embedded within DOCX.

| Subcategory | Elements | Example Tasks |
|-------------|----------|---------------|
| **OLE Objects** | Embedded Excel, PowerPoint, PDFs | Identify embedded object types; Extract embedded content |
| **Linked Files** | Linked images, linked Excel ranges | Identify external dependencies |
| **Media** | Embedded video/audio (rare but exists) | Identify media elements |
| **Advanced Content** | Custom XML, macros, building blocks, OOXML structure | Extract custom XML; Detect macros; Validate OOXML schema |

### Task Examples

1. **Embedded Object Inventory** - List all embedded objects with their types
2. **Excel Extraction** - Extract data from an embedded Excel spreadsheet
3. **Dependency Mapping** - Identify all external file dependencies
4. **Media Detection** - Find all multimedia elements in the document

---

## Task Difficulty Matrix

Mapping categories to difficulty levels based on complexity and required capabilities.

```
                    │ Easy │ Medium │ Hard │ Expert │
────────────────────┼──────┼────────┼──────┼────────┤
Multimodal          │  ✓   │   ✓    │  ✓   │   ✓    │
Formatting/Styles   │  ✓   │   ✓    │  ✓   │   ✓    │
Smart Fields        │      │   ✓    │  ✓   │   ✓    │
Document Structure  │  ✓   │   ✓    │  ✓   │   ✓    │
Tables & Data       │  ✓   │   ✓    │  ✓   │   ✓    │
Forms/Templates     │      │   ✓    │  ✓   │   ✓    │
Collaboration       │  ✓   │   ✓    │  ✓   │   ✓    │
Embedded Content    │      │   ✓    │  ✓   │   ✓    │
```

### Difficulty Definitions

- **Easy**: Single-step extraction, well-defined output, no ambiguity
- **Medium**: Multi-step processing, some interpretation required
- **Hard**: Complex structures, cross-referencing, partial information
- **Expert**: Ambiguous inputs, multi-document reasoning, edge cases

---

## Cross-Category Tasks

Complex tasks that span multiple categories for advanced evaluation.

| Task | Categories Involved | Description |
|------|---------------------|-------------|
| **Figure Audit** | Multimodal + Smart Fields | Extract all figures with captions, numbers, and cross-references |
| **Legal Redline Summary** | Collaboration + Formatting | Summarize tracked changes with formatting context |
| **Form-to-Data Pipeline** | Forms + Tables | Extract form data and related tables as structured output |
| **Document Reconstruction** | Structure + Collaboration | Rebuild document from tracked changes history |
| **Accessibility Audit** | Multimodal + Structure + Formatting | Check for alt text, heading hierarchy, reading order |
| **Contract Comparison** | Comparison + Protection + Collaboration | Compare two contract versions, highlight changes, check signatures |
| **Secure Document Package** | Protection + Watermarks + Metadata | Add watermark, restrict editing, clear sensitive metadata |
| **Internationalization Check** | Typography + Formatting | Validate RTL/LTR handling, font support, text direction |

---

## Evaluation Metrics

### Extraction Tasks

- **Exact Match**: Binary correctness for structured outputs
- **F1 Score**: Precision/recall for list-based extractions
- **Structural Similarity**: For hierarchical outputs (JSON, trees)

### Generation Tasks

- **Schema Compliance**: Does output match expected DOCX structure?
- **Render Equivalence**: Does the generated DOCX render correctly?
- **Round-Trip Accuracy**: Extract → Generate → Extract consistency

### Analysis Tasks

- **Human Evaluation**: For summarization and interpretation
- **Reference-Based**: ROUGE, BLEU for text generation

---

## Open Questions

1. **Read vs Write**: Should agents only extract, or also generate/modify DOCX?
2. **Tool Access**: Do agents get `python-docx` or must they work with raw XML?
3. ~~**Multi-Document**: Include document comparison tasks?~~ ✅ Added comparison subcategory
4. **Language Coverage**: Focus on English or multilingual?
5. **Domain Specificity**: Generic vs legal/medical/government splits?
6. **Security Tasks**: How to handle password-protected test documents?

---

## Current Statistics

| Metric | Count |
|--------|-------|
| Categories | 8 |
| Subcategories | 31 |
| Total Tasks | 310 |
| Easy Tasks | 47 |
| Medium Tasks | 130 |
| Hard Tasks | 110 |
| Expert Tasks | 23 |

See [tasks.yaml](../tasks.yaml) for the complete task definitions.

---

## Next Steps

- [ ] Analyze existing corpus to determine category coverage
- [ ] Design specific task instances for each category
- [ ] Create ground truth annotations
- [ ] Define evaluation harness
- [ ] Build leaderboard infrastructure
