// Who took each dish's photo. Only licences that allow reuse and changes; the page at
// /photos shows the credit they ask for. Each photo is cropped, resized and lightly
// colour corrected, and none visibly shows an allergen the catalogue does not list for the dish.

export interface PhotoCredit {
  dish: string;
  author: string;
  licence: string;
  source: string;
}

export const PHOTO_CREDITS: readonly PhotoCredit[] = [
  {
    dish: "Mysore Masala Dosa",
    author: "Shah Naisargi",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:MaisoormaslaDosa_Sanklap_Mumbai.jpg",
  },
  {
    dish: "Chettinad Chicken",
    author: "Yummy O Yummy",
    licence: "CC BY 2.0",
    source: "https://commons.wikimedia.org/wiki/File:Chicken_Chettinad_(15914101122).jpg",
  },
  {
    dish: "Rava Upma",
    author: "Upendra Kanda",
    licence: "CC BY 2.0",
    source: "https://commons.wikimedia.org/wiki/File:Bowl_of_delicious_upma_(6005013773).jpg",
  },
  {
    dish: "Idli Sambar",
    author: "Sutapa Pal",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Idli_Sambar-Noida-UP-SP004.jpg",
  },
  {
    dish: "Medu Vada",
    author: "Ravi Talwar",
    licence: "CC BY 2.0",
    source: "https://commons.wikimedia.org/wiki/File:Medu_Vada_with_chutnies.jpg",
  },
  {
    dish: "Masala Dosa",
    author: "Sumitbanti",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Masala_Dosa_(Bengaluru).JPG",
  },
  {
    dish: "Lemon Rice",
    author: "Nithyasrm",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Picture_of_Lemon_rice_dish.JPG",
  },
  {
    dish: "Veg Manchurian",
    author: "vgnavada",
    licence: "CC0",
    source: "https://wordpress.org/photos/photo/292682210a/",
  },
  {
    dish: "Kung Pao Chicken",
    author: "George N",
    licence: "CC BY 2.0",
    source: "https://commons.wikimedia.org/wiki/File:Kung_Pao.jpg",
  },
  {
    dish: "Chilli Paneer",
    author: "Shah Naisargi",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:ChillyPaneer_HomeMade_Mumbai.jpg",
  },
  {
    dish: "Schezwan Fried Rice",
    author: "Vinodbharani27",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Spicy_Schezwan_fried_rice.jpg",
  },
  {
    dish: "Egg Fried Rice",
    author: "M N Swarna",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Egg_FriedRice-Home-AndhraPradesh-003.jpg",
  },
  {
    dish: "Veg Hakka Noodles",
    author: "Aparna Balasubramanian",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Hakka_Noodles.JPG",
  },
  {
    dish: "Paneer Biryani",
    author: "Sakurakat",
    licence: "CC0",
    source: "https://commons.wikimedia.org/wiki/File:Veg_Biriyani_Vishwanand_2026-01-28.jpg",
  },
  {
    dish: "Egg Biryani",
    author: "Nirav bulsara",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Egg_biryani.JPG",
  },
  {
    dish: "Veg Dum Biryani",
    author: "ShimaP",
    licence: "CC0",
    source: "https://commons.wikimedia.org/wiki/File:Vegetablebiryani.jpg",
  },
  {
    dish: "Mutton Biryani",
    author: "Avaya2024",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Bashmoti_chal_diye_Biriyani.jpg",
  },
  {
    dish: "Hyderabadi Chicken Biryani",
    author: "Dheerajk88",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Chicken_Hyderabadi_Biryani.JPG",
  },
  {
    dish: "Pav Bhaji",
    author: "BHAAGIi",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Bhaji_pav.jpg",
  },
  {
    dish: "Vada Pav",
    author: "Samdhal",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Vada_Pav_-_A_Burger_for_Common_Men_in_India.jpg",
  },
  {
    dish: "Pani Puri",
    author: "Sutapa Pal",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Gol_Guppas-Noida-UP-SP001.jpg",
  },
  {
    dish: "Dabeli",
    author: "Kanikatwl",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Daabeli.JPG",
  },
  {
    dish: "Bhel Puri",
    author: "Rashmeet Kaur",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:IndianFood_Bhelpuri.jpg",
  },
  {
    dish: "Chicken Kathi Roll",
    author: "Thamizhpparithi Maari",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:An_Aesthetic_Chicken_Roll.jpg",
  },
  {
    dish: "Sprouts Chaat",
    author: "VIRENDRA SINGH",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:SPROUTED_MOONG_DAL_MOTH.jpg",
  },
  {
    dish: "Paneer Tikka Salad",
    author: "SuVaM Epicure",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Dishoom_Paneer_Tikka.jpg",
  },
  {
    dish: "Millet Khichdi",
    author: "Medhi jyoti",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Kodo_millet_khichdi.jpg",
  },
  {
    dish: "Grilled Chicken Bowl",
    author: "Swetha B Chandran",
    licence: "CC0",
    source: "https://wordpress.org/photos/photo/2186ac74ed/",
  },
  {
    dish: "Quinoa Salad",
    author: "Joey Doll",
    licence: "CC BY 2.0",
    source: "https://commons.wikimedia.org/wiki/File:Quinoa_salad_(29307761548).jpg",
  },
  {
    dish: "Rasmalai",
    author: "Subhransuphotography",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Ras_Malaai.jpg",
  },
  {
    dish: "Fruit Custard",
    author: "Bigul Malayi",
    licence: "CC0",
    source: "https://wordpress.org/photos/photo/899697349b/",
  },
  {
    dish: "Peanut Chikki",
    author: "Prakrutim",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Peanut_Chikki_With_Caramel.jpg",
  },
  {
    dish: "Gulab Jamun",
    author: "Billjones94",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Gulab_Jamun_from_West_Bengal,_India,_photographed_by_Yogabrata_Chakraborty,_on_December_26,_2022.jpg",
  },
  {
    dish: "Chocolate Brownie",
    author: "Andy Li",
    licence: "CC0",
    source: "https://commons.wikimedia.org/wiki/File:Homemade_brownie_(ginger)_-_T_@_The_Dials_2024-01-06.jpg",
  },
  {
    dish: "Jeera Rice",
    author: "P1898",
    licence: "CC BY 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Jeera_bhaat_Cumin_rice_at_Brasserie_on_3_foods_December_17_2026_Conrad_Manila_Pasay_09.jpg",
  },
  {
    dish: "Chole Bhature",
    author: "Sutapa Pal",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Chole_Bhature-Noida-UP-SP002.jpg",
  },
  {
    dish: "Dal Makhani",
    author: "Nithyasrm",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Dal_makhani.JPG",
  },
  {
    dish: "Aloo Paratha",
    author: "Nithyasrm",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Picture_of_soft_Aloo_paratha.JPG",
  },
  {
    dish: "Rogan Josh",
    author: "Spice Eats",
    licence: "CC BY 3.0",
    source: "https://commons.wikimedia.org/wiki/File:Rogan_Josh_Kashmiri.jpg",
  },
  {
    dish: "Butter Chicken",
    author: "Famartin",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:2020-02-22_20_57_16_Butter_chicken_in_tomato_sauce_with_fenugreek_at_Karma_Modern_Indian_in_Washington,_D.C.jpg",
  },
  {
    dish: "Paneer Butter Masala",
    author: "Nithyascorner",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Paneerbuttermasala.JPG",
  },
  {
    dish: "Kadai Paneer",
    author: "Yummy O Yummy",
    licence: "CC BY 2.0",
    source: "https://commons.wikimedia.org/wiki/File:Kadai_Paneer_(15913018051).jpg",
  },
  {
    dish: "Fish Fry",
    author: "Shobha Elizabeth John",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Backwater_karimeen.JPG",
  },
  {
    dish: "Crab Masala",
    author: "Deboli Dutta",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Spicy_Masala_Crab.JPG",
  },
  {
    dish: "Veg Thali (Coastal)",
    author: "Manukrishnan80",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Kerala_Sadhya_(%E0%B4%95%E0%B5%87%E0%B4%B0%E0%B4%B3_%E0%B4%B8%E0%B4%A6%E0%B5%8D%E0%B4%AF_).jpg",
  },
  {
    dish: "Prawn Curry",
    author: "Prads2189",
    licence: "CC BY-SA 4.0",
    source: "https://commons.wikimedia.org/wiki/File:Prawn_Malai_Curry.jpg",
  },
];

/** The licence's own page: "CC BY-SA 4.0" is by-sa/4.0. */
export function licenceUrl(licence: string): string {
  const [, kind, version] = /^CC (BY(?:-SA)?) (\d\.\d)$/.exec(licence) ?? [];
  return kind && version
    ? `https://creativecommons.org/licenses/${kind.toLowerCase()}/${version}/`
    : "https://creativecommons.org/publicdomain/zero/1.0/";
}
