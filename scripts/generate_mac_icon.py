import os
from PIL import Image, ImageDraw

def generate_mac_icon():
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mark_path = os.path.join(root_dir, "logo", "01_master", "pegasus_mark_white_transparent.png")
    output_dir = os.path.join(root_dir, "build", "release")
    os.makedirs(output_dir, exist_ok=True)
    master_path = os.path.join(output_dir, "AppIcon_master.png")

    # 1. Load the original white mark
    mark_img = Image.open(mark_path).convert("RGBA")
    
    # Get original dimensions and maintain aspect ratio
    orig_w, orig_h = mark_img.size
    
    # 2. Create the master canvas (1024x1024, transparent background)
    canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    
    # 3. Draw a macOS style squircle (rounded rectangle) background
    # Standard macOS Big Sur app icon squircle bounding box: 824x824 inside 1024x1024 (100px margins on each side)
    # Corner radius is approximately 225px for 1024x1024.
    margin = 100
    box_size = 1024 - (margin * 2) # 824
    corner_radius = 180
    
    x0, y0 = margin, margin
    x1, y1 = 1024 - margin, 1024 - margin
    
    # Draw solid black squircle
    draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=corner_radius,
        fill=(3, 3, 3, 255) # Sleek premium black matching our panel theme
    )
    
    # 4. Proportically scale the white mark to fit inside the squircle
    # We want the mark to take up about 70% of the squircle's size (575px maximum dimension - 15% larger than 500px)
    target_max = 575
    if orig_w > orig_h:
        new_w = target_max
        new_h = int(orig_h * (target_max / orig_w))
    else:
        new_h = target_max
        new_w = int(orig_w * (target_max / orig_h))
        
    mark_resized = mark_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    
    # 5. Center the mark inside the 1024x1024 canvas
    offset_x = (1024 - new_w) // 2
    offset_y = (1024 - new_h) // 2
    
    canvas.paste(mark_resized, (offset_x, offset_y), mark_resized)
    
    # Save the master image
    canvas.save(master_path, "PNG")
    print(f"Generated master icon at: {master_path}")

if __name__ == "__main__":
    generate_mac_icon()
