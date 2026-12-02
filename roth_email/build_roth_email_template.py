"""Builds roth_email_builder.xlsx: fill in a few cells, get a ready-to-paste Roth-conversion email.

Tabs
  Inputs  - pick a template style, fill the yellow value cells
  Blocks  - the paragraph library (editable text, per-style on/off, per-email override)
  Email   - the assembled email, one line per row; copy the column and paste as text

Run:  python3 build_roth_email_template.py [output.xlsx]
"""
import sys
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.formatting.rule import FormulaRule
from openpyxl.worksheet.datavalidation import DataValidation

OUT = sys.argv[1] if len(sys.argv) > 1 else "roth_email_builder.xlsx"

FONT = "Arial"
STYLE1 = "Style 1 - Multi-year plan"
STYLE2 = "Style 2 - Limited cash / short window"

# ---------------------------------------------------------------- styles
f_norm = Font(name=FONT, size=10)
f_bold = Font(name=FONT, size=10, bold=True)
f_title = Font(name=FONT, size=14, bold=True, color="1F3864")
f_hdr = Font(name=FONT, size=10, bold=True, color="FFFFFF")
f_input = Font(name=FONT, size=10, color="0000FF")           # blue = typed input
f_note = Font(name=FONT, size=9, italic=True, color="595959")
f_calc = Font(name=FONT, size=9, color="7F7F7F")             # grey = formula, do not edit
fill_hdr = PatternFill("solid", start_color="1F3864")
fill_input = PatternFill("solid", start_color="FFF2CC")
fill_sect = PatternFill("solid", start_color="D9E1F2")
fill_calc = PatternFill("solid", start_color="F2F2F2")
thin = Side(style="thin", color="BFBFBF")
box = Border(left=thin, right=thin, top=thin, bottom=thin)
wrap_top = Alignment(wrap_text=True, vertical="top")

# ------------------------------------------------------- inputs definition
# (label, placeholder, sample value, note).  placeholder=None -> section header row
FIELDS = [
    ("Who / delivery", None, None, None),
    ("Client names (greeting)", "{clients}", "Chris and Tikva", "Reads as: Dear {clients},"),
    ("Packet link (Box etc.)", "{packet_link}", "https://rebalance.box.com/s/example", "Paste the URL. In the email, select the words and Ctrl+K if you want it as a hyperlink."),
    ("Personal note (optional line)", "{personal_note}", "I hope summer is going well thus far!", "Used by the 'Personal note' block only when it is switched on."),
    ("Sign-off word", "{signoff}", "Warm regards", "Comma is added for you."),
    ("Your name", "{advisor}", "Christie", ""),
    ("The conversion plan", None, None, None),
    ("Conversion amount", "{conv_amount}", "$55k each", "Type it as it should read, e.g. '$55k each' or '$250K'."),
    ("First conversion year", "{start_year}", "2027", ""),
    ("Last conversion year", "{end_year}", "2034", ""),
    ("Number of years converting", "{conv_years}", "10", "Used by the 'Roth at death' block."),
    ("Target tax bracket", "{bracket}", "22%", "Include the % sign."),
    ("Person who has RMDs first", "{rmd_person}", "Tikva", ""),
    ("First RMD year", "{rmd_year}", "2035", ""),
    ("RMD start age", "{rmd_age}", "75", ""),
    ("One-time conversion amount", "{onetime_amt}", "$114k", "Only if there is a separate one-off conversion."),
    ("One-time conversion year", "{onetime_year}", "2026", ""),
    ("Example conversion amount", "{example_conv}", "$150K", "Used in the 'pay taxes from cash' illustration."),
    ("Number of scenarios run", "{scenarios}", "10", ""),
    ("Results from the packet", None, None, None),
    ("Break-even age(s)", "{breakeven}", "87 C/82 T", "e.g. '87 C/82 T' or '90/86'."),
    ("Lifetime tax savings", "{tax_savings}", "$364K", ""),
    ("Projection year", "{target_year}", "2050", ""),
    ("Roth share of assets", "{roth_pct}", "32%", ""),
    ("Roth value", "{roth_value}", "$3.5M", "Also used by the 'Roth at death' block (e.g. '$9 million')."),
    ("Traditional IRA share of assets", "{trad_pct}", "15%", ""),
    ("Traditional IRA value", "{trad_value}", "$1.6M", ""),
    ("IRA balance with NO conversions", "{no_conv_value}", "$2.6M", ""),
    ("Spare fields (rename the placeholder if you like)", None, None, None),
    ("Spare 1", "{custom1}", "", "Use {custom1} inside any block's text."),
    ("Spare 2", "{custom2}", "", ""),
    ("Spare 3", "{custom3}", "", ""),
    ("Spare 4", "{custom4}", "", ""),
    ("Spare 5", "{custom5}", "", ""),
    ("Spare 6", "{custom6}", "", ""),
]

# ------------------------------------------------------ block library
# (section, name, text, style1, style2, gap_after)   gap: Y = blank line after, N = no blank line
BLOCKS = [
    ("Opening", "Greeting", "Dear {clients},", "Y", "Y", "Y"),
    ("Opening", "Opening - annual review", "In our annual review, I told you we'd take a look at the possibility of doing Roth conversions, and how that might help with your tax burden long-term.", "Y", "N", "Y"),
    ("Opening", "Opening - following up on last meeting", "In our last meeting, we promised to look at the opportunities to convert traditional IRA/401k monies over to Roth IRAs, and I wanted to get back to you with some insights. Thank you for your patience!", "N", "Y", "Y"),
    ("Opening", "Employment-situation note", "If your employment situation stays the same, this year and the following year present a good opportunity for you.", "N", "Y", "Y"),
    ("Approach", "Retirement income / pay taxes from cash", "When in retirement, you will have much less income and therefore lower taxes than you have historically paid, which bodes well for converting parts of your IRAs to Roth IRAs.  However, the most beneficial way to approach conversions is to use cash savings to pay the taxes.  For example, if you are aiming to convert {example_conv}, the full {example_conv} moves from IRA to IRA.  Since you do not have a large bucket of funds to pay the conversion taxes with, years and years of Roth conversions do not make as much sense for you from a tax savings perspective as others.  However, there are other reasons to consider this step.", "N", "Y", "Y"),
    ("Approach", "Criteria - intro (list)", "There are several things we consider when helping clients examine if a conversion is a sound idea:", "Y", "N", "N"),
    ("Approach", "Criteria 1", "1. Does it help significantly with a tax burden over many years?", "Y", "N", "N"),
    ("Approach", "Criteria 2", "2. Is there a desire to leave money to heirs in Roth IRAs?", "Y", "N", "N"),
    ("Approach", "Criteria 3", "3. When will the individuals have more money overall as a result of doing conversions?", "Y", "N", "N"),
    ("Approach", "Criteria 4", "4. Are there non-retirement funds to pay the taxes on conversion amounts?", "Y", "N", "Y"),
    ("Approach", "Criteria - short paragraph", "In analyzing Roth conversions, we look for a few key things - lifetime tax savings due to reduced RMDs, how much money can be positioned in a Roth overall to benefit your heirs, and when/if you will have more money in your nest egg for doing the conversions.  We've run through at least {scenarios} different scenarios to analyze the optimal outcome, based on your current situation.", "N", "Y", "Y"),
    ("Plan", "Multi-year conversion strategy", "There are many ways to tackle these.  In your case, I examined conversions of {conv_amount} from years {start_year}-{end_year}.  {rmd_year} is when {rmd_person} will need to begin RMDs at age {rmd_age}.  This seems like it would keep you in about the {bracket} bracket and just below IRMAA surcharges for the majority of the years.  A few years, we'd have to fine-tune.", "Y", "N", "Y"),
    ("Plan", "One-time conversion", "I also have one conversion of {onetime_amt} modeled for {onetime_year} in this scenario.", "Y", "N", "Y"),
    ("Packet", "Packet link - highlights", "Here is a packet to review: {packet_link}  - and below are a few highlights.", "Y", "N", "Y"),
    ("Packet", "Packet link - reports", "You can review the reports here: {packet_link}", "N", "Y", "Y"),
    ("Packet", "Chart intro (not in standard reports)", "This chart is not found in the standard reports but is useful in viewing the tax savings:", "N", "Y", "Y"),
    ("Packet", "Screenshot slot A", "[Paste screenshot here]", "N", "Y", "Y"),
    ("Results", "Break-even - detailed", "Your break-even age (where you would begin to have more money as a result of the conversions), is {breakeven}.", "Y", "N", "Y"),
    ("Results", "Break-even - short", "In your case, you will not have a bigger nest egg until ages {breakeven}.", "N", "Y", "Y"),
    ("Results", "Screenshot slot B", "[Paste screenshot here]", "Y", "Y", "Y"),
    ("Results", "Lifetime tax savings", "Over your lifetimes, you'd save an estimated {tax_savings} in taxes.", "Y", "N", "Y"),
    ("Results", "Screenshot slot C", "[Paste screenshot here]", "Y", "N", "Y"),
    ("Results", "Roth vs traditional at projection year", "Following this path, an estimated {roth_pct} of your assets would be in Roth IRAs by {target_year}, Roth value approx {roth_value}, and ~{trad_pct} in traditional IRA monies, {trad_value}.  (See Balance Sheet in packet).", "Y", "N", "Y"),
    ("Results", "No-conversion comparison", "If you don't do any conversions, the amount in your IRAs may be at {no_conv_value}, which is all taxable over 10 years to a non-spouse beneficiary upon death.", "Y", "N", "Y"),
    ("Results", "Roth at death (alternate scenario)", "However, if we look at converting about {conv_amount}, (if new employment income does not come onto the scene), continue with that amount for about {conv_years} years, your Roth IRAs could exceed {roth_value} at death.  That is money that will never be taxed again.  This is best illustrated on the Balance Sheet report in the packet.", "N", "Y", "Y"),
    ("Results", "IRMAA caution", "We'd have to be mindful about IRMAA surcharges if we pursue this path.", "Y", "N", "Y"),
    ("Closing", "Disclosure - projections / not a CPA", "My disclosure on this work is that these are only projections meant to be a guide, using the information we have currently.  These are not recommendations or tax advice, as I am not a CPA. I simply want to lay out for you what the options can look like in the context of your individual financial plan.  Please consult a tax advisor prior to proceeding with any Roth conversions.", "Y", "N", "Y"),
    ("Closing", "Disclosure - share with tax preparer", "We encourage you to share this analysis with your tax preparer and fine-tune the amounts based on their guidance.  As you know, we are not licensed to give tax advice, but can assist with tax planning, as illustrated in this work.", "N", "Y", "Y"),
    ("Closing", "Closing - set up a meeting", "Please review and let me know if you would like to set up a meeting to discuss this further!", "Y", "N", "Y"),
    ("Closing", "Closing - lots to digest", "We recognize this is a lot of information to digest.  If you would like to set up a time to discuss or incorporate into our next meeting, we are happy to do so.", "N", "Y", "Y"),
    ("Closing", "Personal note", "{personal_note}", "N", "Y", "Y"),
    ("Closing", "Sign-off", "{signoff},", "Y", "Y", "N"),
    ("Closing", "Your name", "{advisor}", "Y", "Y", "N"),
] + [("Spare", f"Spare block {i}", "", "", "", "Y") for i in range(1, 9)]

wb = Workbook()

# =====================================================================  INPUTS
ws = wb.active
ws.title = "Inputs"
ws.sheet_view.showGridLines = False
ws["A1"] = "Roth Conversion Email Builder - Inputs"
ws["A1"].font = f_title
ws["A2"] = ("1) Pick a template style.   2) Fill the yellow cells (type each value exactly as it should read in the email).   "
            "3) On the 'Blocks' tab, switch individual paragraphs on/off if needed.   4) On the 'Email' tab, copy the text and paste it into your email.")
ws["A2"].font = f_note
ws["A3"] = ("Sample data from a real-style example is loaded so you can see how it works. To start a new email: select B8:B42, press Delete, "
            "and retype. Blank fields show up as {placeholders} on the Email tab, highlighted, so nothing is silently left out.")
ws["A3"].font = f_note
for r in (2, 3):
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)
    ws[f"A{r}"].alignment = wrap_top
    ws.row_dimensions[r].height = 28

ws["A5"] = "Template style"
ws["A5"].font = f_bold
ws["B5"] = STYLE1
ws["B5"].font = Font(name=FONT, size=10, bold=True, color="0000FF")
ws["B5"].fill = fill_input
ws["B5"].border = box
ws.merge_cells("B5:C5")
ws["D5"] = "Style 1 = multi-year conversion plan with break-even & balance-sheet results. Style 2 = limited cash / short window."
ws["D5"].font = f_note
dv = DataValidation(type="list", formula1=f'"{STYLE1},{STYLE2}"', allow_blank=False)
ws.add_data_validation(dv)
dv.add("B5")
STYLE_CELL = "Inputs!$B$5"

for c, h in zip("ABCD", ["Field", "Value (type here)", "Placeholder", "Note"]):
    ws[f"{c}7"] = h
    ws[f"{c}7"].font = f_hdr
    ws[f"{c}7"].fill = fill_hdr
    ws[f"{c}7"].border = box

token_rows = []
r = 8
for label, token, sample, note in FIELDS:
    if token is None:
        ws[f"A{r}"] = label
        for c in "ABCD":
            ws[f"{c}{r}"].fill = fill_sect
            ws[f"{c}{r}"].font = f_bold
    else:
        ws[f"A{r}"] = label
        ws[f"A{r}"].font = f_norm
        ws[f"B{r}"] = sample
        ws[f"B{r}"].font = f_input
        ws[f"B{r}"].fill = fill_input
        ws[f"B{r}"].number_format = "@"     # keep text so 22% stays "22%", not 0.22
        ws[f"B{r}"].alignment = Alignment(horizontal="left")
        ws[f"C{r}"] = token
        ws[f"C{r}"].font = Font(name=FONT, size=10, color="7F7F7F")
        ws[f"D{r}"] = note
        ws[f"D{r}"].font = f_note
        token_rows.append(r)
        for c in "ABCD":
            ws[f"{c}{r}"].border = box
    r += 1
FIRST_INPUT_ROW, LAST_INPUT_ROW = 8, r - 1
ws.column_dimensions["A"].width = 38
ws.column_dimensions["B"].width = 38
ws.column_dimensions["C"].width = 18
ws.column_dimensions["D"].width = 80
ws.freeze_panes = "A8"

# ===================================================================== BLOCKS
wsb = wb.create_sheet("Blocks")
wsb.sheet_view.showGridLines = False
wsb["A1"] = "Paragraph library"
wsb["A1"].font = f_title
wsb["A2"] = ("Edit any paragraph's text freely; {placeholders} are filled from the Inputs tab. Style 1 / Style 2 columns say which paragraphs each template style uses. "
             "'Override' forces a paragraph on (Y) or off (N) for this one email, whatever the style says - clear it afterwards. 'Blank line after': Y = blank line, N = lines stay together (used for lists and sign-off).")
wsb["A2"].font = f_note
wsb.merge_cells("A2:L2")
wsb["A2"].alignment = wrap_top
wsb.row_dimensions[2].height = 40
wsb["A3"] = ("Grey columns (Include, Preview, Lines, Start) are formulas - don't edit. To add a paragraph, use a Spare row at the bottom (type text, then Y under a style or in Override). "
             "To insert one mid-list: right-click a row > Insert, then copy the grey formulas down from the row above.")
wsb["A3"].font = f_note
wsb.merge_cells("A3:L3")
wsb["A3"].alignment = wrap_top
wsb.row_dimensions[3].height = 28

HDR = 5
heads = ["#", "Section", "Paragraph", "Text (editable)", STYLE1, STYLE2, "Blank line after (Y/N)",
         "Override (Y/N)", "Include", "Preview with your inputs", "Lines", "Start"]
for i, h in enumerate(heads, 1):
    c = wsb.cell(row=HDR, column=i, value=h)
    c.font = f_hdr
    c.fill = fill_hdr
    c.border = box
    c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
wsb.row_dimensions[HDR].height = 42

B0 = HDR + 1
B1 = HDR + len(BLOCKS)

# nested SUBSTITUTE over every placeholder row
def subst(base):
    expr = base
    for t in token_rows:
        expr = f'SUBSTITUTE({expr},Inputs!$C${t},IF(Inputs!$B${t}="",Inputs!$C${t},Inputs!$B${t}))'
    return expr

for i, (sec, name, text, s1, s2, gap) in enumerate(BLOCKS):
    r = B0 + i
    wsb[f"A{r}"] = i + 1
    wsb[f"B{r}"] = sec
    wsb[f"C{r}"] = name
    wsb[f"D{r}"] = text
    wsb[f"E{r}"] = s1 or None
    wsb[f"F{r}"] = s2 or None
    wsb[f"G{r}"] = gap
    wsb[f"I{r}"] = (f'=IF(TRIM(D{r})="","N",IF(H{r}<>"",UPPER(H{r}),'
                    f'IF(INDEX(E{r}:F{r},MATCH({STYLE_CELL},$E${HDR}:$F${HDR},0))="Y","Y","N")))')
    wsb[f"J{r}"] = f'=IF(I{r}<>"Y","",{subst(f"D{r}")})'
    wsb[f"K{r}"] = f'=IF(I{r}="Y",1+IF(UPPER(G{r})="Y",1,0),0)'
    wsb[f"L{r}"] = 1 if i == 0 else f"=L{r-1}+K{r-1}"
    for c in "ABCDEFGHIJKL":
        cell = wsb[f"{c}{r}"]
        cell.border = box
        cell.font = f_calc if c in "IJKL" else f_norm
        cell.alignment = wrap_top if c in "BCDJ" else Alignment(horizontal="center", vertical="top")
        if c in "IJKL":
            cell.fill = fill_calc
        if c in "DEFGH":
            cell.fill = fill_input if c in "EFGH" else PatternFill()
            if c in "DEFGH":
                cell.font = f_input if c in "EFGH" else f_norm
widths = dict(A=4, B=10, C=30, D=80, E=14, F=14, G=12, H=11, I=9, J=60, K=6, L=6)
for c, w in widths.items():
    wsb.column_dimensions[c].width = w
wsb.freeze_panes = f"D{B0}"

dv_yn = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
wsb.add_data_validation(dv_yn)
dv_yn.add(f"E{B0}:H{B1}")
wsb.conditional_formatting.add(f"I{B0}:I{B1}", FormulaRule(formula=[f'$I{B0}="Y"'], fill=PatternFill("solid", start_color="C6EFCE", end_color="C6EFCE"), font=Font(name=FONT, color="006100", bold=True)))
wsb.conditional_formatting.add(f"A{B0}:D{B1}", FormulaRule(formula=[f'$I{B0}<>"Y"'], font=Font(name=FONT, color="A6A6A6")))

# ===================================================================== EMAIL
we = wb.create_sheet("Email")
we.sheet_view.showGridLines = False
E0, E1 = 6, 6 + 119           # 120 output lines
RNG_L = f"Blocks!$L${B0}:$L${B1}"
RNG_J = f"Blocks!$J${B0}:$J${B1}"
we["A1"] = "Email - ready to copy"
we["A1"].font = f_title
we["A2"] = (f'="Template: "&{STYLE_CELL}&"   |   Unfilled placeholders: "&'
            f'SUMPRODUCT(LEN(A{E0}:A{E1})-LEN(SUBSTITUTE(A{E0}:A{E1},"{{","")))'
            f'&IF(SUMPRODUCT(LEN(A{E0}:A{E1})-LEN(SUBSTITUTE(A{E0}:A{E1},"{{","")))>0,"  (yellow lines - fill them on Inputs)","  (none)")')
we["A3"] = (f'="To copy: select A{E0} to A"&SUMPRODUCT(MAX((A{E0}:A{E1}<>"")*ROW(A{E0}:A{E1})))&", Ctrl+C, then paste into the email as plain text '
            f'(Gmail: Ctrl+Shift+V.  Outlook: Paste Options > Keep Text Only).  Blue lines are screenshot slots - replace them."')
we["A2"].font = f_bold
we["A3"].font = f_note
we["A3"].alignment = wrap_top
we.row_dimensions[3].height = 28
we["A5"] = "Email text"
we["A5"].font = f_hdr
we["A5"].fill = fill_hdr
for i in range(E0, E1 + 1):
    n = f"ROWS($A${E0}:A{i})"
    we[f"C{i}"] = f"=IFERROR(MATCH({n},{RNG_L},1),0)"
    we[f"A{i}"] = (f'=IF(C{i}=0,"",IF({n}=INDEX({RNG_L},C{i}),INDEX({RNG_J},C{i}),""))')
    we[f"A{i}"].font = Font(name=FONT, size=11)
    we[f"A{i}"].alignment = wrap_top
    we[f"C{i}"].font = f_calc
we.column_dimensions["A"].width = 110
we.column_dimensions["B"].width = 3
we.column_dimensions["C"].hidden = True      # helper: which paragraph each line comes from
we.conditional_formatting.add(f"A{E0}:A{E1}", FormulaRule(formula=[f'ISNUMBER(SEARCH("{{",A{E0}))'], fill=PatternFill("solid", start_color="FFEB9C", end_color="FFEB9C")))
we.conditional_formatting.add(f"A{E0}:A{E1}", FormulaRule(formula=[f'ISNUMBER(SEARCH("[",A{E0}))'], fill=PatternFill("solid", start_color="DDEBF7", end_color="DDEBF7")))

wb.move_sheet("Email", offset=0)
wb.save(OUT)
print("wrote", OUT, "| blocks", len(BLOCKS), "| placeholders", len(token_rows), "| inputs rows", FIRST_INPUT_ROW, "-", LAST_INPUT_ROW)
