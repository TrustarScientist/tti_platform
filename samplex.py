student_name = input("your name: ")
scores = []
for i in range(5):
    score = float(input(f"Enter score for subject {i+1}: "))
    scores.append(score)

average = sum(scores) / len(scores)

grade = ""

"""
    Average
Grade
70–100
A
60–69
B
50–59
C
45–49
D
40–44
E
Below 40
F
"""

if average >= 70:
    grade = "A"
elif average >= 60:
    grade = "B"
elif average >= 50:
    grade = "C"
elif average >= 45:
    grade = "D"
elif average >= 40:
    grade = "E"
else:
    grade = "F"

print(f"{student_name}'s grade is: {grade}")