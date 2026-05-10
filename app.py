import os
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
CORS(app)

# --- CONFIGURE UPLOAD FOLDER ---
UPLOAD_FOLDER = 'static/uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True) 
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

def get_db_connection():
    conn = sqlite3.connect('library.db')
    conn.row_factory = sqlite3.Row 
    return conn

# --- DATABASE INITIALIZATION ---
def init_db():
    conn = get_db_connection()
    
    # Books Table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS Books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            isbn TEXT UNIQUE NOT NULL,
            category TEXT NOT NULL,
            coverImage TEXT NOT NULL,
            status TEXT DEFAULT 'available'
        )
    ''')
    
    # Users Table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS Users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL
        )
    ''')

    # Borrow History Table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS Borrow_History (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_title TEXT NOT NULL,
            user_name TEXT NOT NULL,
            action TEXT NOT NULL,
            action_date DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    conn.commit()
    conn.close()

# Initialize tables on startup
init_db()


# --- IMAGE SERVING ROUTE ---
@app.route('/static/uploads/<filename>')
def serve_image(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)


# --- BOOK ROUTES ---
@app.route('/api/books', methods=['GET', 'POST'])
def handle_books():
    conn = get_db_connection()
    
    if request.method == 'GET':
        books = conn.execute('SELECT * FROM Books').fetchall()
        conn.close()
        
        book_list = [dict(ix) for ix in books]
        for book in book_list:
            # Format the image URL so the frontend can display it correctly
            book['coverImage'] = f"http://127.0.0.1:5000/{book['coverImage']}"
            
        return jsonify(book_list)
    
    if request.method == 'POST':
        title = request.form.get('title')
        author = request.form.get('author')
        isbn = request.form.get('isbn')
        category = request.form.get('category')
        status = 'available'
        
        image_file = request.files.get('coverImage')
        
        if not image_file or image_file.filename == '':
            return jsonify({"error": "No image selected!"}), 400

        # Save the file securely
        filename = secure_filename(image_file.filename)
        save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        image_file.save(save_path)
        
        # Always use forward slashes for the DB path so URLs work correctly
        db_image_path = f"static/uploads/{filename}"

        try:
            conn.execute(
                'INSERT INTO Books (title, author, isbn, category, coverImage, status) VALUES (?, ?, ?, ?, ?, ?)',
                (title, author, isbn, category, db_image_path, status)
            )
            conn.commit()
            conn.close()
            return jsonify({"message": "Book added successfully!"}), 201
        except sqlite3.IntegrityError:
            conn.close()
            # If DB fails (e.g. duplicate ISBN), delete the uploaded image to save space
            if os.path.exists(save_path):
                os.remove(save_path)
            return jsonify({"error": "A book with this ISBN already exists!"}), 400

@app.route('/api/books/<int:book_id>', methods=['DELETE'])
def delete_book(book_id):
    conn = get_db_connection()
    try:
        # 1. Find the book to get its image path
        book = conn.execute('SELECT coverImage FROM Books WHERE id = ?', (book_id,)).fetchone()
        
        if book:
            image_path = book['coverImage']
            # Delete the image file from the server if it exists
            if os.path.exists(image_path):
                os.remove(image_path)
                
        # 2. Delete the book from the database
        conn.execute('DELETE FROM Books WHERE id = ?', (book_id,))
        conn.commit()
        
        return jsonify({"message": "Book deleted successfully!"}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


# --- AUTHENTICATION ROUTES ---
@app.route('/api/register', methods=['POST'])
def register():
    data = request.get_json()
    conn = get_db_connection()
    hashed_password = generate_password_hash(data['password'])
    
    try:
        conn.execute(
            'INSERT INTO Users (name, email, password, role) VALUES (?, ?, ?, ?)',
            (data['name'], data['email'], hashed_password, data['role'])
        )
        conn.commit()
        conn.close()
        return jsonify({"message": f"{data['role'].capitalize()} account created successfully!"}), 201
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({"error": "An account with this email already exists."}), 400

@app.route('/api/login', methods=['POST'])
def login():
    data = request.get_json()
    conn = get_db_connection()
    
    user = conn.execute(
        'SELECT * FROM Users WHERE email = ? AND role = ?', 
        (data['email'], data['role'])
    ).fetchone()
    conn.close()
    
    if user and check_password_hash(user['password'], data['password']):
        user_data = {
            "id": user["id"],
            "name": user["name"],
            "email": user["email"],
            "role": user["role"]
        }
        return jsonify({"message": "Login successful", "user": user_data}), 200
    else:
        return jsonify({"error": "Invalid credentials or incorrect account type."}), 401


# --- BORROW/RETURN & HISTORY ROUTES ---
@app.route('/api/books/<int:book_id>/action', methods=['PUT'])
def book_action(book_id):
    data = request.get_json()
    new_status = data['status']  # Expects 'checked-out' or 'available'
    user_name = data['user_name']
    book_title = data['book_title']
    
    action_type = "Borrowed" if new_status == 'checked-out' else "Returned"

    conn = get_db_connection()
    try:
        # 1. Update the book's status in Books table
        conn.execute('UPDATE Books SET status = ? WHERE id = ?', (new_status, book_id))
        
        # 2. Log the event in Borrow_History table
        conn.execute(
            'INSERT INTO Borrow_History (book_title, user_name, action) VALUES (?, ?, ?)',
            (book_title, user_name, action_type)
        )
        conn.commit()
        return jsonify({"message": "Database updated successfully!"}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()

@app.route('/api/history', methods=['GET'])
def get_history():
    conn = get_db_connection()
    history = conn.execute('SELECT * FROM Borrow_History ORDER BY action_date DESC').fetchall()
    conn.close()
    return jsonify([dict(ix) for ix in history])

if __name__ == '__main__':
    app.run(debug=True, port=5000)